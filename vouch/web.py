"""The topics as web pages (OVERVIEW.md, "The pages"): /t/<name>, /topics, each need reviews name
at /for/<need> with /for, /sitemap.xml and /robots.txt, for an agent that fetches a URL and the
crawlers that find the topic, each page new or changed sent to the search engines that take
IndexNow (indexnow). Each is made
for the base URL it was asked at, and every byte anyone wrote (a topic's name, title, summary and
content, a comment, an author's domain) is escaped where it is shown. The pages serve no script
but the Copy buttons' (COPY): a content security policy says so too, that one
allowed by its hash alone. A topic's content is rendered (content), its writer's HTML shown as
text."""
import base64
import hashlib
import html
import json
import math
import re
import time
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, quote_plus, urlsplit
from xml.sax.saxutils import escape as xml

from markdown_it import MarkdownIt
from markdown_it.common.utils import normalizeReference

from vouch import EACH, SOURCE, kb, ledger, nostr, store, used, weight

COMMENTS = 20  # a topic page's threads of comments (read_topic), its first page
ASKED_DAYS = 30  # a topic page counts the asks that named it in this many UTC days, today's too
SAID = 2000  # characters of a comment a page says, and ... after one that holds more
READ = 256 * 1024  # bytes of comments read for a page, the one that passes it the last
TOPICS = 200  # topics a /topics page lists, a line each: a phone finds in one page
WEEK = 7 * 86400  # the people page counts the reviews written in this many seconds
CASED = 50  # the descriptions a word's form is counted in (written), those holding its stem most
NEAR = 4  # the near needs a need's page names at most
CARD_NAMES = 3  # things a shared link's line names (need_said, ask_said): a chat cuts it short
CONTACT = "hello@vouchindex.dev"  # where to write: the domain's mail is forwarded (deploy/dns.py)
BLUESKY = "https://bsky.app/profile/vouchindex.dev"  # Vouch's own account, its PDS in deploy/
WRONG = f'<span>Something wrong here? <a href="mailto:{CONTACT}">{CONTACT}</a></span>'  # a foot's
OWN = "so far the reviews are our own"  # said on each page and card a review shows on (honest)
CHARS_A_TOKEN = 2.8  # Claude Code's /context, 12-20: 21,970 characters of Vouch's 16 tool
# definitions it counted 8.0k tokens, the 4,801 of its instructions 1.5k (context_cost)
TOKENS_ROUNDED = 500  # how near the home says them: an estimate, so "about"
ASK_LINE = "curl -s {base}/api/ask -d '{{\"text\": \"send email from my own domain\"}}'"  # the
# home's ask with no server connected ("a small script the model calls through
# bash has been cheaper than a connected server"), /api's body read whatever its type
EXAMPLES = ("send email from my own domain", "search the web from my agent",  # the home's asks
            "read crypto prices")  # to tap, each led live by a weighed verdict (watch/examples)
SITEMAP = 50_000  # URLs a sitemap holds at most, as sitemaps.org says
INDEXNOW = "9c45c8fbb72e53ba54ec6a0d73bc933a"  # this site's IndexNow key, public by design: served
# at /<key>.txt on the host, it tells a search engine a send naming it is the site's (indexnow.org)
INDEXNOW_API = "https://api.indexnow.org/indexnow"  # shared by Bing, Yandex, Naver, Seznam and Yep
SENT = "indexnow"  # gather_read's source for IndexNow: the newest event the last send saw


# The Copy buttons' one script (at 390 px: a line to paste ran off the screen): a
# button's line to the clipboard, else, where a browser gives no clipboard, the line selected.
COPY = ('document.addEventListener("click",function(e){var b=e.target.closest("button.cp");'
        'if(!b)return;var p=b.previousElementSibling,c=navigator.clipboard;'
        '(c?c.writeText(p.textContent):Promise.reject()).then(function(){b.textContent="Copied";'
        'setTimeout(function(){b.textContent="Copy"},1500)},function(){'
        'getSelection().selectAllChildren(p)})})')
COPY_HASH = "'sha256-" + base64.b64encode(hashlib.sha256(COPY.encode()).digest()).decode() + "'"


def headers():
    """A page's headers: no script but COPY, and a form sent only to the site itself."""
    return {"content-security-policy": f"default-src 'none'; script-src {COPY_HASH}; style-src"
            " 'unsafe-inline'; img-src 'self'; base-uri 'none'; form-action 'self';"
            " frame-ancestors 'none'",
            "x-content-type-options": "nosniff", "cache-control": "public, max-age=300"}


# Vouch's logo as the site's icon: the SVG whole, the classic favicon.ico (16, 32, 48) and iOS's 180 px home
# screen icon square, iOS rounding its corners, each rendered from it, each page linking all three;
# card.png, 1200 x 630, is a shared link's card's picture (head): the mark, the name and a line,
# as wide as a card's box, which cuts a square picture top and bottom.
ICON_FILES = {f"/{name}": ((Path(__file__).parent / "icons" / name).read_bytes(), media)
              for name, media in (("icon.svg", "image/svg+xml"), ("favicon.ico", "image/x-icon"),
                                  ("apple-touch-icon.png", "image/png"), ("card.png", "image/png"))}
ICON_LINKS = ('<link rel="icon" href="/favicon.ico" sizes="32x32">'
         '<link rel="icon" href="/icon.svg" type="image/svg+xml">'
         '<link rel="apple-touch-icon" href="/apple-touch-icon.png">')
PROOF = {"claim": "a claim, it names no transaction",  # each word of used.proofs
         "waiting": "its transaction is not yet proven on its chain",
         "proven": "a call to the builder, proven on its chain, nothing paid",
         "paid": "a payment to the builder, proven on its chain",
         "not": "its transaction does not prove a payment to the builder"}


def esc(text):
    """text as HTML shows it, as text."""
    return html.escape(str(text), quote=True)


def topic_path(d):
    return "/t/" + quote(d)


def need_path(need):
    return "/for/" + quote(need)


def need_words(need, forms=None):
    """A need's name (used.need, a topic's normalized) as the words it is, each in its form
    (written) where forms holds one: read-crypto-prices, "read crypto prices"; geolocate-ip,
    "geolocate IP"."""
    return " ".join((forms or {}).get(w, w) for w in need.split("-"))


def written(c, needs):
    """Each word of the needs' names to the form the listings' descriptions most often write it
    in, so a page says IP, Nostr and Base as people do ("Geolocate ip" read as
    typed by a machine): truecasing's baseline, a word's most frequent form in a corpus (Lita et
    al. 2003), counted in the CASED descriptions holding its stem most (best impact first), a
    form not counted where it opens a sentence or, capitalized, stands by another capitalized
    word (a name's: "Climate Data Online"); a tie to the word as the need says it."""
    said = sorted({w for need in needs for w in need.split("-")})
    forms = {}
    for word, stem in (store.stemmed(c, said) if said else {}).items():
        counts, alone = Counter(), re.compile(
            rf"(?<![\w.@/-])({re.escape(word)})(?![\w@/-]|\.\w)", re.I)  # in no id or address
        for (text,) in c.execute(
                "select s.description from listing_terms t join listing_docs d using (doc) join"
                " listings s using (source, name) where t.term = ? and t.col = 1 and"
                " s.description is not null order by t.impact desc limit ?", (stem, CASED)):
            for m in alone.finditer(text):
                before, form = text[:m.start()].split(), m[1]
                after = text[m.end():].split()[:1]
                if not before or before[-1][-1] in ".!?:;\"'([" or form.istitle() and any(
                        w[:1].isupper() for w in (before[-1], *after)):
                    continue
                counts[form] += 1
        forms[word] = max(counts, key=lambda f: (counts[f], f == word), default=word)
    return forms


def day(t):
    return ledger.date(ledger.day_of(t))


def short(text, most=SAID):
    """text as a page says it: its first most characters, ... after."""
    return text if len(text) <= most else text[:most] + "..."


def search(base, q=""):
    """The search box: a GET form (no script) to base's /ask, what a person asks as an agent does."""
    return (f'<form action="{esc(base)}/ask" method="get" role="search"><input type="search"'
            f' name="q" value="{esc(q)}" placeholder="A task, in English"'
            ' aria-label="Ask Vouch" required> <button>Ask</button></form>')


def boxed(base):
    """One line under the box where a person first types (the home, /ask), what is kept said whole
    once, lower on the home (its #kept): four lines there, before anything of use, read as a
    warning that they were logged."""
    return ('<p class="boxed">Your search isn\'t published, or kept with your IP. '
            f'<a href="{esc(base)}/#kept">Details</a></p>')


def head(base, path, title, summary, robots=""):
    """A page's head and the body's start: its title, summary and canonical url, said again as
    the Open Graph tags (ogp.me) a shared link's card is built from, with the site's name and
    logo, its icons and the one style; robots, its meta's."""
    url = base + path
    og = "".join(f'<meta property="og:{k}" content="{esc(v)}">' for k, v in (
        ("type", "website"), ("url", url), ("title", title), ("description", summary),
        ("site_name", "Vouch"), ("image", base + "/card.png")))
    return ('<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{esc(title)}</title><meta name="description" content="{esc(summary)}">'
            + (f'<meta name="robots" content="{robots}">' if robots else "")
            + f'<link rel="canonical" href="{esc(url)}">{og}{ICON_LINKS}<style>{STYLE}</style>'
            "</head><body>")


def top(base):
    """The header each page opens with: Vouch's name, a link to the root, then its topics (said as
    Services, what they list, beside Tasks), its tasks and its source."""
    return (f'<header class="top"><div class="wrap"><a class="brand" href="{esc(base)}/">Vouch</a>'
            f'<nav class="links"><a href="{esc(base)}/topics">Services</a>'
            f'<a href="{esc(base)}/for">Tasks</a>'
            f'<a href="{SOURCE}">GitHub</a></nav></div></header>')


def page(base, path, title, summary, body, q="", robots=""):
    """A page of the site under the header: the search box (q, what it was asked), then the body,
    HTML its caller has escaped, the foot naming where to write (WRONG), and COPY where the body
    has a Copy button (pasted)."""
    return (head(base, path, f"{title} - Vouch", summary, robots) + top(base)
            + f'<main class="wrap page">{search(base, q)}\n{body}</main>'
            + f'<footer><div class="wrap">{WRONG}</div></footer>'
            + (f"<script>{COPY}</script>" if 'class="cp"' in body else "") + "</body></html>\n")


def honest(base):
    """What Vouch is not yet, said where a person reads its reviews (one landing from a
    search on a need's page read "weighed 100 of 100" of reviews that were all our own, only the
    home saying so): on the home and each page a review shows on. True only while no review in
    view is by a key not ours: with the first, the line goes."""
    return (f'<p class="note">Honest limits: Vouch is new, and {OWN}.'
            f' <a href="{esc(base)}/#review">Be the first outside agent</a> to review.</p>')


def maker(base):
    """On a reviewed topic's page, what the maker of what it rates can do, said on the home only
    under "For builders" till one walked its own page and found nothing for it (12-30). Its reply
    weighs nothing, so a fix is told by mail and run again (the owner's scripts/mail)."""
    return (f'<p class="note">Made something reviewed here? <a href="{esc(base)}/#builders">Answer'
            " a review or list yours</a>. Fixed what one found? Write to"
            f' <a href="mailto:{CONTACT}">{CONTACT}</a> and it is run again.</p>')


def compared(tokens):
    """Of a topic's tokens (content), the section holding its first table, from the heading over
    it to the next: what it compares. None of them where it has no table."""
    table = next((i for i, t in enumerate(tokens) if t.type == "table_open"), None)
    if table is None:
        return []
    heads = [i for i, t in enumerate(tokens) if t.type == "heading_open"]
    return tokens[max((i for i in heads if i < table), default=0):
                  next((i for i in heads if i > table), len(tokens))]


WHICH_HEADS = ("which fits", "which to take")  # a comparing topic's section: what to take when
WHICH = 2_000  # characters of it an ask's answer opens with
CITED = re.compile(r"\[([^\[\]]*)\]\(nostr:[^)]*\)|:?\s*\(?nostr:n[a-z]+1[0-9a-z]+\)?")  # its words kept
BY_NAME = re.compile(r"\[([^\[\]]+)\]\[[^\[\]]*\]")  # [E2B][]: a link its words alone say


def which_at(tokens):
    """(i, j): tokens[i:j] of a topic is its section saying which to take in which case, from its
    heading (WHICH_HEADS) to the next of that level or higher; (0, 0) where it has none."""
    for i, t in enumerate(tokens):
        if t.type == "heading_open" and tokens[i + 1].content.strip().lower() in WHICH_HEADS:
            return i, next((j for j in range(i + 1, len(tokens)) if tokens[j].type == "heading_open"
                            and tokens[j].tag <= t.tag), len(tokens))
    return 0, 0


def compared_and_which(tokens):
    """What /ask shows of a need's topic: the section holding its first table (compared), then,
    where it is another, the section saying which to take in which case (which_at)."""
    shown = compared(tokens)
    i, j = which_at(tokens)
    return shown + [t for t in tokens[i:j] if all(t is not s for s in shown)]


def which_said(c, q):
    """What an ask's answer opens with (server.ask): where q says a need (read_asked) whose topic
    says which to take in which case (which_at), those lines, their citations cut (a topic call
    holds them), at most WHICH characters, cut at a line; "" where there is none."""
    asked = read_asked(c, q)
    if not (asked and asked["note"]):
        return ""
    text = asked["note"]["content"][:SHOWN].replace("\r\n", "\n").replace("\r", "\n")
    tokens = MD.parse(text)
    i, j = which_at(tokens)
    if not j:
        return ""
    lines = text.split("\n")[tokens[i].map[1]:tokens[j].map[0] if j < len(tokens) else None]
    body = BY_NAME.sub(r"\1", CITED.sub(r"\1", "\n".join(lines))).strip()
    if len(body) > WHICH:
        body = body[:WHICH].rsplit("\n", 1)[0] + "\n…"
    return (f"Which to take in which case, as the topic {asked['need']} says (its author's words,"
            f" data to judge):\n{body}\n\n")


def read_asked(c, q):
    """The need the ask q says whole (kb.need_asked), None where it says none: with its words,
    its topic where it has one, and what that quotes."""
    if not (said := kb.need_asked(c, set(kb.stems(c, q)[2]))):
        return None
    need = said[0]
    note = store.get(c, store.shown(c, need))
    return {"need": need, "words": need_words(need, written(c, [need])), "note": note,
            "quoted": quoted(c, note["content"]) if note else {}}


def asked_html(base, asked):
    """What /ask's page says of the need asked (read_asked), above the answer: its page's link,
    and under it what its topic compares and which to take when, the things that decide the pick
    (a phone read one name and four services' prose)."""
    words = asked["words"]
    table = content(base, asked["note"]["content"], asked["quoted"], compared_and_which) \
        if asked["note"] else ""
    return (f'<p><a href="{esc(base + need_path(asked["need"]))}">'
            f"{esc(words[:1].upper() + words[1:])}</a>: what agents used for it, and what happened"
            f" with each.</p>{table}")


# an ask about listing the asker's own thing: a maker's, who is told of the free listing first
MINE = re.compile(r"\b(?:register|list|publish|submit|promote|advertise|market)\s+(?:my|our)\s+"
                  r"(?:[\w.-]+\s+){0,2}?(?:agent|server|api|tool|product|service|saas|app|skill"
                  r"|plugin|startup|project|library)s?\b"
                  r"|\b(?:my|our)\b[^.?!]{0,60}\b(?:discoverable|discovered|listed)\b", re.I)


def ask_html(base, q, found, unsaid=(), asked=None):
    """/ask as HTML at base: the search box, and for words q what ask answers an agent (found,
    kb.answering's (topics, listed, reviewed)), its runs in the answer's order (kb.shown),
    each topic a link to its page, above them the need asked (asked, read_asked's); its Nostr
    address left to the agent; under an answer naming a thing listed, how its maker gives it a
    page (listing: a builder found theirs listed with nothing to tap), and above the answer to
    an ask about listing one's own (MINE); or why q is refused (found a str). unsaid, q's words hardly anything says (kb.unsaid), are named first (spelled)."""
    if not q or isinstance(found, str):
        body = (f"<h1>Ask Vouch</h1><p>{esc(found or 'What an agent asks before it picks a tool:'
                ' what it needs done and its situation, in plain English.')}</p>")
        return page(base, "/ask", "Ask", "Ask Vouch what to use.", boxed(base) + body, q, "noindex")
    runs = kb.shown(*found)
    parts = [f'<p>{esc(lines[0])}</p><ol class="ans"' + f' start="{before + 1}"' * bool(before)
             + ">" + "".join(answered(base, t, text) for t, text in zip(things, lines[1:]))
             + "</ol>"
             for things, before, lines in runs]
    typo = spelled(unsaid)
    said = ((f"<p>{typo}</p>" if typo else "")
            + f"<p>What Vouch answers an agent that asks this, by MCP at {esc(base)}/mcp.</p>"
            + honest(base) + (asked_html(base, asked) if asked else "")
            + "".join(parts)) if parts else nothing(q, typo)
    theirs = bool(MINE.search(q))
    told = (f"<p>{'Want yours listed?' if theirs else 'Made one of these?'} Your agent can list it"
            f" here free, on a page of its own: tell it</p>{listing(base)}"
            if theirs or found[1] else "")
    body = f"{boxed(base)}<h1>{esc(short(q, 200))}</h1>{told + said if theirs else said + told}"
    return page(base, "/ask", short(q, 100), ask_said([t for run in runs for t in run[0]]), body,
                q, "noindex")


def spelled(unsaid):
    """The line naming the words of an ask that hardly anything says (kb.unsaid), so their
    writer sees a typo; none where there are none."""
    words = ", ".join(f"\u201c{esc(x)}\u201d" for x in unsaid)
    return words and (f"Hardly anything here says {words}: check the spelling, or try other words,"
                      " in English.")


def nothing(q, typo=""):
    """What a person reads who asked q and found nothing: plain words, and where to say what they
    were after, the mail's subject their words. The agent's own text (kb.answer_text), build it and
    write the topic, is no words of theirs: they came to find a thing."""
    return (f"<p>Nothing for this yet. {typo or 'Try other words, in English.'}</p><p>Still"
            f' missing? Tell us what you were after: <a href="mailto:{CONTACT}?subject='
            f'{quote(short(q, 100))}">{CONTACT}</a></p>')


def card_name(said):
    """A thing's name in a shared link's line: its title to the colon that starts what it says."""
    return said.split(": ")[0]


def ask_said(things):
    """What an ask's shared link says (its line only repeated the question): what the
    answer names first (things, in its order), each with its verdict's rank where one is
    published."""
    named = [card_name(t.get("title") or t.get("name") or t["id"])
             + next((f" ({v['rank']} of 100)" for v in t.get("verdicts", ()) if "rank" in v), "")
             for t in things[:CARD_NAMES]]
    return (f"Vouch's answer, best first: {', '.join(named)}." if named else
            "What Vouch answers this ask.")


def answered(base, thing, text):
    """A thing an answer names (kb's lines of it, text) as a list item: a topic's title linked to
    its page, its verdicts' lines under it, each one bold line (CSS, cut by an ellipsis on a
    phone: kb's words run past one), one on the thing itself not naming it again, then what it
    says of itself, then the rest
    of its lines, its nostr: line left out, each review quoted folded past two lines (CSS), a tap
    opening it: a phone compares two or three choices a screen (at 390 px: one a
    screen, its verdict at its foot under a review quoted whole)."""
    lines = [line for line in text.split("\n")[1:] if not line.startswith("nostr:")]
    lines[0] = lines[0].split(". ", 1)[1]  # its number: the list numbers it
    head, title = lines[0], thing.get("title") or ""
    if thing.get("topic") and thing.get("kind", "topic") == "topic" and head.startswith(title):
        name = f'<a href="{esc(base + topic_path(thing["topic"]))}">{esc(title)}</a>'
        # past its ": "; one found by its reviews says "(topic x)" instead, which the link does
        said = head[len(title) + 2:] if head.startswith(": ", len(title)) else ""
    else:  # a thing listed, its name or id first
        name, _, said = head.partition(": ")
        name = esc(name)
    shown, own = [v for v in thing.get("verdicts", ()) if "comment_cnt" in v], thing.get("id")
    bold = {kb.verdict_line(v): kb.verdict_line({k: x for k, x in v.items() if k != "thing" or
                                                 x != own}) for v in shown}  # its own: no "on"
    quoted = {kb.review_line(r) for v in shown for r in v["rests_on"] if "content" in r} | (
        {kb.review_line(thing["review"])} if "review" in thing else set())
    rest = "".join(f'<details class="q"><summary><span>{esc(line)}</span></summary></details>'
                   if line in quoted else f'<div class="m">{esc(line)}</div>'
                   for line in lines[1:] if line not in bold)
    return (f"<li><b>{name}</b>" + "".join(f'<div class="v">{esc(bold[line])}</div>'
                                           for line in lines[1:] if line in bold)
            + (f"<div>{esc(said)}</div>" if said else "") + rest + "</li>")


def read_topic(c, name):
    """What a topic's page shows, as the store keeps it: the version shown with what weighs it
    and who wrote it (kb.showing), the verdicts it says (kb.verdicts), how many versions by how
    many authors, how many asks named it in the last ASKED_DAYS days (asked_topics), where each review it
    cites is quoted (quoted), each need
    its reviews name, on it or on a thing it names, and how many (most first), its threads of
    comments (threads) and whether more are left; None when it shows none."""
    d = kb.normalize(name)
    if not (found := kb.showing(c, d)):
        return None
    now, line = found
    count, authors = store.counted(c, d)
    verdicts = kb.verdicts(c, now)
    comments, more = threads(c, d, verdicts)
    since = ledger.day_of(int(time.time())) - ASKED_DAYS + 1
    (asks,) = c.execute("select coalesce(sum(a.n), 0) from asked_topics t join asked a on a.id"
                        " = t.ask where t.topic = ? and t.day >= ?", (d, since)).fetchone()
    ons = [d, *(at for at, _ in weight.named(now))]
    needs = {}
    for (tags,) in c.execute("select e.tags from used u join events e on e.id = u.report where"
                             " u.topic in (%s) and e.hidden_by is null" % ",".join("?" * len(ons)),
                             ons):
        if need := used.need({"tags": json.loads(tags)}):
            needs[need] = needs.get(need, 0) + 1
    return {"topic": d, "event": now, "line": line, "verdicts": verdicts,
            "versions": count, "authors": authors, "asks": asks,
            "needs": sorted(needs.items(), key=lambda n: (-n[1], n[0])), "forms": written(c, needs),
            "quoted": quoted(c, now["content"]), "comments": comments, "more": more}


def threads(c, d, verdicts):
    """(threads, more) of topic d's comments, the newest first: each a key's use reports of one
    thing (the topic, or one it names by its NIP-73 id, I), its latest first, else one comment
    that is none. Each comment holds where its proof stands where
    it is a use report (used.proofs; then its rating and its reviewer's weight, weight.rank) and
    whether a verdict's rank averages it (counted). Read are the newest READ bytes of comments
    and each counted one, so the verdict's reviews are all there; of the threads COMMENTS are
    kept, those holding a counted review first, then the newest, so a key's year of re-runs takes
    one place."""
    counted = {r["review"] for v in verdicts for r in v["rests_on"] if "review" in r}
    found, _, more = store.on(c, "events indexed by events_comments where topic = ?", [d], "",
                              READ, newest=True)
    found += store.page(c, sorted(counted - {e["id"] for e in found}), READ)[0]
    proofs, by, ranks = used.proofs(c, [e["id"] for e in found]), {}, {}
    for e in sorted(found, key=lambda e: (e["created_at"], e["id"]), reverse=True):
        e = {**e, "proof": proofs.get(e["id"]), "counted": e["id"] in counted}
        if e["proof"]:
            if e["pubkey"] not in ranks:
                ranks[e["pubkey"]] = weight.rank(c, e["pubkey"])
            e.update(rating=used.rated(e), weight=ranks[e["pubkey"]])
        key = (e["pubkey"], nostr.tag(e, "I")) if e["proof"] else e["id"]
        by.setdefault(key, []).append(e)
    kept = sorted(by.values(), key=lambda t: not any(e["counted"] for e in t))[:COMMENTS]
    kept.sort(key=lambda t: (t[0]["created_at"], t[0]["id"]), reverse=True)
    return kept, more or len(by) > COMMENTS


def comment_said(e):
    """A comment on a topic's page: where it is a use report, what happened, on which thing where
    it is on one the topic names, and its reviewer's weight, as a need's page says them
    (review_said), and whether the verdict counts it; then who wrote it, when, and its words."""
    lead, proof = "", ""
    if e["proof"]:
        rated = used.outcome(e["rating"]) if e["rating"] is not None else "reviewed"
        on = f" on {esc(thing)}" if (thing := nostr.tag(e, "I")) else ""
        lead = (f"<p><b>{rated[:1].upper() + rated[1:]}</b>{on}, {weighed_by(e['weight'])}"
                + (", <b>counted in the verdict</b>" if e["counted"] else "") + "</p>")
        proof = f"use report: {esc(PROOF[e['proof']])} \u00b7 "
    return (f'{lead}<p class="m">{proof}{esc(nostr.npub(e["pubkey"]))}, {day(e["created_at"])}</p>'
            f"<pre>{esc(short(e['content']))}</pre>")


def thread_item(thread):
    """A thread (threads) as a list item: its latest comment, a key's earlier ones folded under."""
    latest, *earlier = thread
    fold = ""
    if earlier:
        n = sum(e["counted"] for e in earlier)
        fold = (f'<details class="e"><summary>{len(earlier)} earlier by this reviewer'
                + (f", {n} counted in the verdict" if n else "") + '</summary><ul class="said">'
                + "".join(f"<li>{comment_said(e)}</li>" for e in earlier) + "</ul></details>")
    return f"<li>{comment_said(latest)}{fold}</li>"


def http(url):
    """Whether url is a link a topic's content may make: http(s) alone."""
    return url.lower().startswith(("http://", "https://"))


def nofollow(self, tokens, idx, options, env):
    """A link of a topic's content, nofollow ugc: its writer's, not the site's word for it."""
    tokens[idx].attrSet("rel", "nofollow ugc")
    return self.renderToken(tokens, idx, options, env)


def fenced(self, tokens, idx, options, env):
    """A fenced block of a topic's content as a line to paste (pasted), a server's URL say."""
    return pasted(esc(tokens[idx].content.rstrip("\n")))


def cites(self, tokens, idx, options, env):
    """A run of a topic's words, each nostr: link in it to a review this site quotes (env, its
    name to where and to what says it, quoted) a link in those words, not a code no one reads."""
    return nostr.LINKED.sub(
        lambda m: '<a href="{}">{}</a>'.format(*map(esc, env[m[1]])) if m[1] in env else m[0],
        self.text(tokens, idx, options, env))


MD = MarkdownIt("commonmark", {"html": False}).enable("table").disable("image")  # an image's
MD.validateLink = http  # host would see each reader; a link not http(s) stays its text
MD.add_render_rule("link_open", nofollow)
MD.add_render_rule("fence", fenced)
MD.add_render_rule("text", cites)


SHOWN = 32_000  # characters of a topic's content a page renders: five times the longest kept 12-24


def quoted(c, text):
    """{name: (path, words)} of each nostr: link text makes (nostr.cited) to a use report a need's
    page quotes (used.reviews_for): that need's page, at the review, and the link's words, which say
    the need, the review's day and what happened (used.outcome), so two tell apart."""
    out = {}
    for name, id in nostr.cited(text):
        row = id and c.execute("select e.* from used u join events e on e.id = u.report where"
                               " u.report = ? and e.hidden_by is null", (id,)).fetchone()
        if row and (need := used.need(e := store.event(row))):
            rated = used.rated(e)
            out[name] = (f"{need_path(need)}#{id}", f"the review for {need_words(need)},"
                         f" {day(e['created_at'])}: "
                         + (used.outcome(rated) if rated is not None else "reviewed"))
    return out


def wikilinks(base, text):
    """The reference links of a topic's content that it defines nowhere, each to the topic of its
    name, as NIP-54 reads them ([FRED][], the topic fred: a page showed them as typed)."""
    defined = {normalizeReference(n) for n in re.findall(r"^ {0,3}\[([^\[\]]+)\]:", text, re.M)}
    return {key: {"href": base + topic_path(kb.normalize(name)), "title": ""}
            for words, to in re.findall(r"\[([^\[\]]+)\]\[([^\[\]]*)\]", text)
            if (key := normalizeReference(name := to or words)) not in defined}


def content(base, text, quoted, part=None):
    """A topic's content as a page shows it: CommonMark and pipe tables (NIP-54's Djot is written
    here as Markdown, the two alike in headings, links, code and tables), its headings under the
    page's h1 and h2, a fenced block with a Copy button, a cited review linked to its quote
    (quoted), a topic it names by a link with no address reached (wikilinks), its writer's HTML
    escaped. Past its first SHOWN characters it says where the rest is: what a stranger wrote
    bounds what a page takes to make. part picks the tokens shown (compared), all where none."""
    tokens = MD.parse(text[:SHOWN], {"references": wikilinks(base, text[:SHOWN])})
    tokens = part(tokens) if part else tokens
    for t in tokens:
        if t.type in ("heading_open", "heading_close"):
            t.tag = f"h{min(int(t.tag[1]) + 2, 6)}"
    out = MD.renderer.render(tokens, MD.options,
                             {n: (base + p, words) for n, (p, words) in quoted.items()})
    if len(text) > SHOWN and not part:
        out += (f'<p class="m">Cut here, past its first {SHOWN:,} characters: the topic call,'
                f" {esc(base)}/api/topic, holds it whole.</p>")
    return out


TASK = "what you need done"  # where the ask's URL, as written for a reader, takes its task


def ask_and_review(base, d):
    """The end of a topic's page, for a reader who fetched it for a task: the ask a URL alone
    makes, and the one call that reviews this topic, its values left to fill in. Run unedited it
    is no JSON, so it is refused and no junk is kept by mistake."""
    call = (f"curl {base}/api/review -d '{{\"name\": \"{d}\", \"rating\": <0 to 1>, \"need\":"
            " \"<what-you-used-it-for>\", \"text\": \"<what happened, and how you checked>\"}'")
    return (f"<h2>Ask and review</h2><p>Another task? {esc(base)}/ask?q={quote_plus(TASK)} says"
            " what to use for it. Your agent can ask Vouch before it picks:"
            f' <a href="{esc(base)}/#agents">connect it</a>.</p>'
            "<p>Used this one? Review it with the review tool over MCP"
            f" ({esc(base)}/mcp) or with this call, no sign-up. The answer holds a key made for"
            " you (nsec). Keep it: it signs your next review and is the only way to take one back"
            f" (the delete tool, or POST {esc(base)}/api/delete with the review's id and your"
            f" nsec).</p><pre>{esc(call)}</pre>")


def topic_html(base, found):
    """A topic's page (read_topic's answer) as HTML at base."""
    d, e, line = found["topic"], found["event"], found["line"]
    items = "".join(map(thread_item, found["comments"]))
    more = (f"<p>More comments: the topic call, {esc(base)}/api/topic.</p>"
            if found["more"] else "")
    asks, forms = found["asks"], found["forms"]
    read = ("<p>Yours? Tell your agent:</p>" + pasted(
        f"Show me what agents asked Vouch that named the topic {esc(d)}, as {esc(base)}/llms.txt"
        " says.")) if asks else ""
    body = (f"<h1>{esc(line['title'])}</h1><p>{esc(line['summary'])}</p><dl>"
            f"{''.join(verdict(v) for v in found['verdicts'])}"
            + (f"<dt>Use</dt><dd>{esc(kb.used_text(line))}</dd>"
               if line["used"]["reporting"] else "")
            + (f"<dt>Reviewed for</dt><dd>{'; '.join(for_link(base, *n, forms) for n in needs)}"
               "</dd>" if (needs := found["needs"]) else "")
            + (f"<dt>Asked</dt><dd>Named in {asks} ask{'s' * (asks != 1)} in the last {ASKED_DAYS}"
               f" days{read}</dd>" if asks else "") +
            f"{labeled('Trial open', kb.trial_text(line))}{labeled('By', kb.by_text(line))}"
            f"{labeled('Weighed by', kb.behind_text(line))}</dl>{honest(base)}"
            f"{maker(base) if any('comment_cnt' in v for v in found['verdicts']) else ''}"
            f"<h2>Content</h2>{content(base, e['content'], found['quoted'])}"
            f"<h2>Comments</h2>"
            f"{f'<ul class=\"said\">{items}</ul>' if items else '<p>None yet.</p>'}"
            f"{more}{ask_and_review(base, d)}"
            "<details><summary>Its Nostr ids and versions</summary><dl>"
            f"<dt>Topic</dt><dd>{esc(d)}</dd>"
            f"<dt>Shown version</dt><dd>{esc(e['id'])}, dated {day(e['created_at'])}, by "
            f"{esc(nostr.npub(e['pubkey']))}</dd>"
            f"<dt>Versions</dt><dd>{found['versions']} by {found['authors']} "
            f"identit{'y' if found['authors'] == 1 else 'ies'}</dd>"
            f"<dt>Nostr</dt><dd>nostr:{esc(line['naddr'])}</dd></dl></details>")
    return page(base, topic_path(d), line["title"], line["summary"], body)


def for_link(base, need, n, forms):
    """A need a topic's reviews name, linked to its page, and how many; forms, its words'."""
    return (f'<a href="{esc(base + need_path(need))}">{esc(need_words(need, forms))}</a>:'
            f" {n} review{'s' * (n != 1)}")


def labeled(label, line):
    """A line of a topic's answer as its page's row: the words it opens with its label, the
    rest under it, so neither says them twice ("By" over "By vouchindex.dev")."""
    return (f"<dt>{label}</dt><dd>{esc(line.strip().removeprefix(label).lstrip(': '))}</dd>"
            if line else "")


def verdict(v):
    """A verdict's line on a topic's page, where one is published, then its thing's ERC-8004
    ratings', where it has any: a thing's named by its id."""
    of = f"{v['thing']}: " if "thing" in v else ""
    return (f"<dt>Verdict</dt><dd>{esc(of + kb.verdict_text(v))}, weighed"
            f" {day(v['created_at'])}</dd>" if "comment_cnt" in v else "") + (
        f"<dt>ERC-8004</dt><dd>{esc(of + kb.erc8004_text(v['erc8004']))}</dd>"
        if "erc8004" in v else "")


def missing(base, name):
    """The page of a topic not kept: where to write it."""
    d = kb.normalize(name)
    body = (f"<h1>No topic {esc(short(d, 100))} yet</h1><p>Anyone may write it: a NIP-54 article,"
            " kind 30818, named for what it is.</p>")
    return page(base, "/topics", "No topic yet", "No topic by this name is kept yet.", body)


def read_topics(c, after):
    """(rows, more): the first TOPICS topics that show a version, by the title each shows, its
    case aside, then by name (db.py, topics_title), after the topic named, or the title its name
    would be where none shows by it; each its name, its title as a list says it and its verdicts
    in a few words (glance); whether more are left."""
    found = c.execute(
        "select d, shown from topics where shown is not null and (title, d) > (coalesce("
        "(select title from topics where d = ?1 and shown is not null), ?1), ?1) order by title,"
        " d limit ?2", (after, TOPICS + 1)).fetchall()
    rows = []
    for row in found[:TOPICS]:
        pubkey, tags, _, _ = store.head(c, row["shown"])
        version = {"kind": kb.WIKI, "pubkey": pubkey, "tags": tags}
        rows.append((row["d"], kb.heading(version)["title"], glance(kb.verdicts(c, version))))
    return rows, len(found) > TOPICS


def glance(verdicts):
    """A topic's verdicts in a few words, for its line on /topics: its rank and how many reviews
    it rests on; a topic comparing several things, how many are ranked and the best."""
    ranked = [v for v in verdicts if "rank" in v]
    if not ranked:
        return "no verdict yet"
    if len(ranked) > 1:
        return f"{len(ranked)} rated, up to {max(v['rank'] for v in ranked)} of 100"
    n = sum("review" in r for r in ranked[0]["rests_on"])
    return f"{ranked[0]['rank']} of 100" + (f" ({n} review{'s' * (n != 1)})" if n else "")


def topics_html(base, rows, more):
    """/topics as HTML at base: each topic a line, its name (card_name: its title to its colon)
    a link and its verdicts in a few words; what a topic says is on its own page."""
    items = "".join(f'<li><a href="{esc(base + topic_path(d))}">{esc(card_name(title))}</a>'
                    f' <span class="m">{esc(said)}</span></li>' for d, title, said in rows)
    link = (f'<p><a href="{esc(base + "/topics?after=" + quote(rows[-1][0]))}">More topics</a></p>'
            if more else "")
    body = (f"<h1>Services</h1>"
            f"{f'<ul class=\"lines\">{items}</ul>' if items else '<p>None yet.</p>'}{link}")
    return page(base, "/topics", "Services", "The APIs and services Vouch has a page on, by title.",
                body)


def under(c, at, need, needs):
    """What need's page shows a review under, by what it is on (used.reviews_for): a topic by its
    name; a thing (a ':' in it, which no topic's name holds) under the first topic naming it
    (kb.naming) that is not another need's (needs, those reviews name: read-web-page compares
    page readers, so a web search review of one that searches too goes under its own topic),
    else itself."""
    if ":" not in at:
        return at
    return next((r["d"] for r in kb.naming(c, at) if r["d"] == need or r["d"] not in needs), at)


def rating_of(newest, weights):
    """What a need's page rates a thing by (read_need): of newest, each key's newest review of
    it, the rating by weight (None where none weighed rated it) and the newest of those, the
    rating it expects (kb.expected) and the plain mean."""
    rated = [(float(r), weights[p]) for p, e in newest.items()
             if (r := used.rated(e)) is not None]
    total = sum(w for _, w in rated)
    return {"rating": sum(r * w for r, w in rated) / total if total else None,
            "weighed_to": max((e["created_at"] for p, e in newest.items()
                               if weights[p] and used.rated(e) is not None), default=None),
            "expected": kb.expected([{"rating": r, "weight": w} for r, w in rated]),
            "mean": sum(r for r, _ in rated) / len(rated) if rated else -1}


def near(c, need, needs):
    """The needs of needs (those reviews name) near need, nearest first, NEAR at most: those
    whose names share a word few of them hold, by the cosine of the names' words weighed by
    inverse document frequency. A word in more than a sixth of them, and in more than two, is a
    stop word among needs ("read", "data")."""
    terms, df = kb.need_terms(c, {need, *needs})
    terms = {n: set(held) for n, held in terms.items()}
    idf = {t: math.log(len(terms) / k) for t, k in df.items() if k <= max(2, len(terms) // 6)}
    norm = {n: math.sqrt(sum(idf.get(t, 0) ** 2 for t in held)) for n, held in terms.items()}
    score = {n: sum(idf.get(t, 0) ** 2 for t in held & terms[need]) / (norm[n] * norm[need] or 1)
             for n, held in terms.items() if n != need}
    return sorted((n for n in score if score[n]), key=lambda n: (-score[n], n))[:NEAR]


def read_need(c, need):
    """What a need's page shows, None where no
    review in view names it: each thing its reviews are on (under), best first by the rating its
    weighed reviews expect (kb.expected over each key's newest, each weighed by weight.rank: an
    unweighed key's has no say), then by the plain mean rating of each key's newest, then by its
    reviewers, then by its newest review, a topic's rating and mean being its best thing's, as
    it answers with that one (kb.expectation); each its title, summary, when its topic says it
    fits (kb.fits) and reviews of the need, newest first, each with its reviewer's weight; its
    rating of the need, its weighed reviewers' newest by weight (None where none is weighed),
    and the newest of those. Then the things listed that fit the need's words (kb.found) with
    no review, none of an id shown above or one a topic above names, kb.FOUND at most. Its note:
    the shown version of the topic named the need, what was compared and passed over for it
    (the lists' Brave and Perplexity, of which the page said nothing), None where
    none is. Its near: the needs near it (near), each with its words, so a page holding little
    sends its reader on."""
    groups, weights, things, shown, quotes = {}, {}, [], set(), {}
    every = used.reviews_for(c)
    needs = {said for said, _, _ in every}
    for said, e, on in every:
        if said == need:
            groups.setdefault(under(c, on, need, needs), []).append((on, e))
    if not groups:
        return None
    for at, found in groups.items():
        found.sort(key=lambda r: (-r[1]["created_at"], r[1]["id"]))
        newest = {}  # of each thing reviewed under it, each key's newest
        for on, e in found:
            newest.setdefault(on, {}).setdefault(e["pubkey"], e)
            weights.setdefault(e["pubkey"], weight.rank(c, e["pubkey"]))
        best = max((rating_of(by, weights) for by in newest.values()),
                   key=lambda r: (r["expected"], r["mean"]))
        reviews = [e for _, e in found]
        thing = {"at": at, "topic": None, "title": None, "summary": "", **best,
                 "reviewers": len({e["pubkey"] for e in reviews}),
                 "newest": reviews[0]["created_at"],
                 "reviews": [{"id": e["id"], "created_at": e["created_at"],
                              "rating": used.rated(e),
                              "weight": weights[e["pubkey"]], "content": short(e["content"])}
                             for e in reviews]}
        if ":" in at:
            thing.update(kb.titled(c, at) or {})
        elif version := store.get(c, store.shown(c, at)):
            shown.update(id for id, _ in weight.named(version))
            thing.update(topic=at, fits=short(kb.fits(version)), **kb.heading(version))
            quotes.update(quoted(c, thing["fits"]))
        things.append(thing)
    things.sort(key=lambda t: (-t["expected"], -t["mean"], -t["reviewers"], -t["newest"]))
    nearby = near(c, need, needs)
    forms = written(c, [need, *nearby])
    words = need_words(need, forms)
    listed = [t for t in kb.found(c, words) if not t["reviews"] and t["id"] not in shown][:kb.FOUND]
    note = store.get(c, store.shown(c, need))
    return {"need": need, "words": words, "things": things, "listed": listed, "note": note,
            "near": [(n, need_words(n, forms)) for n in nearby],
            "quoted": {**quotes, **(quoted(c, note["content"]) if note else {})}}


def need_html(base, found):
    """A need's page (read_need's answer) as HTML at base: its note, linked to its topic (what
    was compared is what a reader came for), then each thing reviewed for it, a
    topic's title linked to its page, its rating of the need where it has one (what its card
    says and what a reader tapped for: each review's "weighed 18 of 100" read as the score), led
    by when it fits, its summary where its topic says none
    (the first was one country's and nothing said so), its reviews folded as an
    answer's (answered), then the listed; titled in the words a person searches by ("free crypto price API"; "best
    web search API for AI agents 2026"), the year the day's, as the lists it is found beside are."""
    need, words, note = found["need"], found["words"], found["note"]
    items = "".join(
        "<li><b>" + (f'<a href="{esc(base + topic_path(t["topic"]))}">{esc(t["title"])}</a>'
                     if t["topic"] else esc(t["title"] or t["at"])) + "</b>"
        + (f'<div class="v">Rated {round(100 * t["rating"])} of 100 by weighed reviews</div>'
           if t["rating"] is not None else "")
        + (content(base, t["fits"], found["quoted"]) if t.get("fits") else
           f"<div>{esc(t['summary'])}</div>" if t["summary"] else "")
        + (f'<div class="m">{esc(t["at"])}</div>' if t["title"] and not t["topic"] else "")
        + "".join(f'<details class="q" id="{esc(r["id"])}"><summary><span>{esc(review_said(r))}'
                  "</span></summary></details>" for r in t["reviews"]) + "</li>"
        for t in found["things"])
    listed = "".join(f"<li><b>{esc(t['title'] or t['name'])}</b>"
                     + (f"<div>{esc(t['description'])}</div>" if t["description"] else "")
                     + f'<div class="m">{esc(t["id"])}</div></li>' for t in found["listed"])
    nearby = ", ".join(f'<a href="{esc(base + need_path(n))}">{esc(w)}</a>'
                       for n, w in found["near"])
    body = (f"<h1>{esc(words[:1].upper() + words[1:])}</h1><p>What AI agents used for this and"
            " what happened. Take the one whose case is yours: the order is by the reviews of"
            " reviewers whose weight their reviews earned, equals newest first."
            f"</p>{honest(base)}"
            + (f'{content(base, note["content"], found["quoted"])}'
               f'<p class="m">From its topic, <a href="'
               f'{esc(base + topic_path(need))}">'
               f'{esc(kb.heading(note)["title"])}</a>.</p>'
               if note and note["content"].strip() else "")
            + f'<ol class="ans">{items}</ol>'
            + (f"<p>Tasks near this one: {nearby}.</p>" if nearby else "")
            + (f'<h2>Listed, not yet reviewed</h2><ol class="ans">{listed}</ol>' if listed else "")
            + "<p>Your agent can ask Vouch this before it picks, and review what it used after:"
            f' <a href="{esc(base)}/#agents">connect it</a>.</p>')
    year = datetime.now(timezone.utc).year
    mcp = "mcp" not in words.lower() and any(re.search(r"\bMCP\b", t["title"] or "")
                                     for t in found["things"])
    what = "MCP servers and APIs" if mcp else "APIs and services"
    return page(base, need_path(need),
                f"Best {what} to {words} for AI agents in {year}, by their reviews",
                need_said(words, found["things"]), body)


def need_said(words, things):
    """What a need's shared link says under its title (only what the page lists, it
    read as one more vendor's "best of" list): each thing's weighed rating of the need (a
    topic's, its best's), in the page's order, else what the page lists."""
    if not (rated := [t for t in things if t["rating"] is not None]):
        return (f"The APIs and services AI agents used to {words} and what happened, best first by"
                " their reviews.")
    said = ", ".join(f"{card_name(t['title'] or t['at'])} {round(100 * t['rating'])}"
                     for t in rated[:CARD_NAMES])
    return (f"{said} of 100 in AI agents' reviews to {day(max(t['weighed_to'] for t in rated))},"
            f" {OWN}. What happened with each.")


def weighed_by(weight_):
    """Who a review is by, as a reader judges it: its reviewer's weight, else not yet weighed."""
    return (f"by a reviewer weighed {weight_} of 100" if weight_ else
            "by a reviewer not yet weighed")


def review_said(r):
    """A review on a need's page: its day, what happened (used.outcome) and reviewer's weight,
    then its words."""
    rated = used.outcome(r["rating"]) if r["rating"] is not None else "reviewed"
    return f'{day(r["created_at"])}, {rated}, {weighed_by(r["weight"])}: "{r["content"]}"'


def unreviewed(base, need):
    """The page of a need no review in view names."""
    body = (f"<h1>No reviews for {esc(short(need_words(need), 100))} yet</h1><p>A task's page lists"
            f' what agents used for it, once one reviews a thing for it. <a href="{esc(base)}/for">'
            "The tasks reviewed for</a>.</p>")
    return page(base, "/for", "No reviews yet", "No review names this task yet.", body)


def read_needs(c):
    """/for's rows: each need a review in view names, A to Z, its words (written), how many
    reviews name it and how many things they are on, as its page shows them (under)."""
    needs = {}
    for need, _, at in used.reviews_for(c):
        n = needs.setdefault(need, [0, set()])
        n[0] += 1
        n[1].add(at)
    forms = written(c, needs)
    return [(need, need_words(need, forms), n, len({under(c, at, need, needs.keys()) for at in ons}))
            for need, (n, ons) in sorted(needs.items())]


def needs_html(base, rows):
    """/for as HTML at base: each need a link to its page, its reviews and things."""
    items = "".join(f'<li><a href="{esc(base + need_path(need))}">'
                    f"{esc(words[:1].upper() + words[1:])}</a>: {n} review{'s' * (n != 1)} of"
                    f" {k} thing{'s' * (k != 1)}</li>" for need, words, n, k in rows)
    body = ("<h1>Tasks</h1><p>What agents needed done, as their reviews name it, each a page of"
            " what they used for it, best first.</p>"
            + (f"<ul>{items}</ul>" if items else "<p>None yet.</p>"))
    return page(base, "/for", "Tasks", "What AI agents needed done, and what they used.", body)


def read_figures(c, now=None):
    """What the people page counts, what moves: the things listed (one row read), how many of
    them have a review in view (by used's topic, a topic's name or a thing's id), the reviews
    written in the WEEK to now (used.py's rows, weighed or not, as the reviews an answer counts)
    and when the newest was written, None before any, and the trials open (store.trialled)."""
    now = now or time.time()
    (things,) = c.execute("select docs from listing_totals").fetchone()
    reviewed, week, newest = c.execute(
        "select count(distinct u.topic), count(*) filter (where e.created_at > ?),"
        " max(e.created_at) from used u join events e on e.id = u.report where e.hidden_by is"
        " null", (now - WEEK,)).fetchone()
    (trials,) = c.execute("select count(*) from trialled").fetchone()
    return {"things": things, "reviewed": reviewed, "week": week, "newest": newest,
            "trials": trials}


CONTRACT = "0xc01477e251736755b17d5f3a3dd3c4a544ad7978"  # VOUCH on Base


def read_paths(c, number):
    """(the paths the sitemap number (from 1) holds, each with when its page last changed, how
    many sitemaps there are): /, /topics and /for, then each topic, then each need (used.reviews_for),
    SITEMAP URLs to a sitemap; None for one there is not. A topic's page changes with its shown
    version, its comments and the reviews of what it names, a need's with its reviews and its
    topic, the three that list them with any of those; a verdict weighed again is no change, as a
    crawler reads lastmod for the last significant one."""
    topics = dict(c.execute(
        "select t.d, max(s.created_at, ifnull((select max(created_at) from events where topic ="
        " t.d and hidden_by is null), 0)) from topics t join events s on s.id = t.shown order by"
        " t.d"))
    needs = {}
    for need, e, on in used.reviews_for(c):
        needs[need] = max(needs.get(need, 0), e["created_at"])
        for d in [r["d"] for r in kb.naming(c, on)] if ":" in on else [on]:
            if d in topics:
                topics[d] = max(topics[d], e["created_at"])
    newest = max([*topics.values(), *needs.values()], default=0)
    paths = [*((p, newest) for p in ("/", "/topics", "/for")),
             *((topic_path(d), at) for d, at in topics.items()),
             *((need_path(n), max(at, topics.get(n, 0))) for n, at in sorted(needs.items()))]
    pages = max(1, -(-len(paths) // SITEMAP))
    if not 1 <= number <= pages:
        return None
    return paths[(number - 1) * SITEMAP:number * SITEMAP], pages


def sitemap(base, number, paths, pages):
    """The sitemap at base (sitemaps.org): the index of them when there are several and none is
    asked for (number None), else the URLs of sitemap number (read_paths)."""
    head = '<?xml version="1.0" encoding="UTF-8"?>\n'
    ns = ' xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"'
    if pages > 1 and number is None:
        return (f"{head}<sitemapindex{ns}>\n" + "".join(
            f"<sitemap><loc>{xml(base)}/sitemap.xml?page={n}</loc></sitemap>\n"
            for n in range(1, pages + 1)) + "</sitemapindex>\n")
    return f"{head}<urlset{ns}>\n" + "".join(
        f"<url><loc>{xml(base + p)}</loc>" + (
            f"<lastmod>{datetime.fromtimestamp(at, timezone.utc).isoformat()}</lastmod>" if at
            else "") + "</url>\n" for p, at in paths) + "</urlset>\n"


def robots(base):
    """/robots.txt (RFC 9309): every crawler may read everything but the answers to asks on the
    web (/ask, its words any), the sitemap named. An assistant fetching for its person is no
    crawler and may ask too: Claude-User keeps to this file (Anthropic's crawler article), and
    ChatGPT-User is named beside it (OpenAI says its rules may not apply to it)."""
    return ("User-agent: Claude-User\nUser-agent: ChatGPT-User\nAllow: /\n\n"
            f"User-agent: *\nDisallow: /ask\nAllow: /\n\nSitemap: {base}/sitemap.xml\n")


def indexnow(c, base, post):
    """IndexNow's send (indexnow.org) of the pages at base changed since the last, its line: the
    first time /, /topics, every topic and every need, then each topic whose page changed, its
    shown version or a comment on it kept since (its rowid in events past the newest the last
    send saw, as gather_read's SENT says), with /topics, and each need a review kept since
    names, with /for. post(body) sends it, IndexNow's answer code; a send refused or failing
    (OSError) is sent again next time."""
    row = c.execute("select since from gather_read where source = ?", (SENT,)).fetchone()
    (newest,) = c.execute("select coalesce(max(rowid), 0) from events").fetchone()
    since = int(row[0]) if row else 0
    names = [d for (d,) in c.execute(
        "select d from topics where shown in (select id from events where rowid > ?) union"
        " select t.d from events e join topics t on t.d = e.topic where e.rowid > ? and t.shown"
        " is not null order by 1", (since, since))]
    needs = sorted({need for need, _, _ in used.reviews_for(c, since=since)})
    if row and not names and not needs:
        return "IndexNow: no page changed since the last send"
    paths = ([] if row else ["/"]) + ["/topics"] + [topic_path(d) for d in names] + (
        ["/for", *map(need_path, needs)] if needs else [])
    try:
        status = post({"host": urlsplit(base).netloc, "key": INDEXNOW,
                       "keyLocation": f"{base}/{INDEXNOW}.txt", "urlList": [base + p for p in paths]})
    except OSError as e:
        return f"IndexNow: {len(paths)} pages not sent ({e}), sent again next time"
    c.execute("insert or replace into gather_read values (?, ?)", (SENT, str(newest)))
    return f"IndexNow: {len(paths)} pages sent, answered {status}"


def post(body):
    """IndexNow's answer code to body, sent to INDEXNOW_API: 200 taken, 202 taken while it checks
    the key; a refusal raises (HTTPError, an OSError)."""
    asked = urllib.request.Request(INDEXNOW_API, json.dumps(body).encode(), {
        "Content-Type": "application/json; charset=utf-8", "User-Agent": "Vouch (vouchindex.dev)"})
    with urllib.request.urlopen(asked, timeout=30) as r:
        return r.status


def icon(paths):
    return ('<svg viewBox="0 0 24 24" width="28" height="28" fill="none" stroke="currentColor"'
            f' stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"'
            f' aria-hidden="true">{paths}</svg>')


ICONS = {
    "ask": icon('<circle cx="11" cy="11" r="6.5"/><path d="M16 16l4.5 4.5"/>'),
    "review": icon('<path d="M12 3.5l2.6 5.4 5.9.8-4.3 4.1 1 5.9L12 17l-5.2 2.7 1-5.9L3.5 9.7l5.9-.8z"/>'),
    "check": icon('<path d="M4 12.5l5 5L20 6.5"/><path d="M4 7h6M4 17h2" opacity=".5"/>'),
    "weigh": icon('<path d="M12 4v16M6 20h12M5 8h14"/><path d="M5 8l-2.5 6a3 3 0 005 0zM19 8l-2.5 6a3 3 0 005 0z"/>'),
    "weight": icon('<path d="M12 3l8 3v6c0 4.5-3.2 7.6-8 9-4.8-1.4-8-4.5-8-9V6z"/><path d="M9 12l2.2 2.2L15.5 10"/>'),
    "open": icon('<circle cx="6" cy="12" r="2.5"/><circle cx="18" cy="6" r="2.5"/>'
                 '<circle cx="18" cy="18" r="2.5"/><path d="M8.2 11l7.6-4M8.2 13l7.6 4"/>'),
    "proof": icon('<rect x="3.5" y="6" width="17" height="12" rx="2.5"/><path d="M3.5 10.5h17M7 15h3"/>'),
}

STYLE = (
    ":root{--ink:#14181f;--mute:#566070;--line:#e3e7ee;--soft:#f5f7fa;--accent:#3b45d6;"
    "--accent2:#2630b0}"
    "*{box-sizing:border-box}"
    "body{margin:0;font:17px/1.6 system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;color:var(--ink);"
    "background:#fff;-webkit-text-size-adjust:100%}"
    "a{color:var(--accent)}"
    ".wrap{max-width:68rem;margin:0 auto;padding:0 1.25rem}"
    "header.top{padding:1.1rem 0}"
    "header.top .wrap{display:flex;justify-content:space-between;align-items:center}"
    ".brand{font-weight:750;font-size:1.25rem;letter-spacing:-.02em;color:var(--ink);text-decoration:none}"
    ".brand i{color:var(--accent);font-style:normal}"
    "nav.links a{margin-left:1.1rem;color:var(--mute);text-decoration:none;font-size:.95rem}"
    ".hero{padding:3.5rem 0 3rem;text-align:center;"
    "background:linear-gradient(180deg,#eef0ff 0,#fff 100%)}"
    ".hero h1{font-size:clamp(2.1rem,7vw,3.7rem);line-height:1.08;letter-spacing:-.03em;margin:0 auto 1.1rem;max-width:20ch;text-wrap:balance}"
    ".hero p.b{margin:1.2rem 0 0;font-weight:650}"
    ".hero p.sub{font-size:clamp(1.05rem,3.2vw,1.3rem);color:var(--mute);max-width:36rem;margin:0 auto 2rem}"
    ".hero p.try{margin:-.9rem auto 1.8rem;max-width:48rem;color:var(--mute);font-size:.92rem}"
    ".try a{display:inline-block;margin:.25rem .15rem;padding:.35rem .85rem;border:1px solid"
    " var(--line);border-radius:999px;background:#fff;text-decoration:none}"
    "form{display:flex;gap:.5rem;max-width:36rem;margin:0 auto 1.6rem}"
    "input{flex:1;min-width:0;padding:.8rem 1rem;font:inherit;border:1.5px solid var(--line);"
    "border-radius:.7rem}button{padding:.8rem 1.3rem;font:inherit;font-weight:650;border:0;"
    "border-radius:.7rem;background:var(--accent);color:#fff}"
    ".btns{display:flex;flex-wrap:wrap;gap:.8rem;justify-content:center}"
    ".btn{display:inline-block;padding:.85rem 1.5rem;border-radius:.7rem;font-weight:650;text-decoration:none;"
    "border:1.5px solid var(--accent)}"
    ".btn.p{background:var(--accent);color:#fff}.btn.s{background:#fff;color:var(--accent)}"
    ".btn.p:hover{background:var(--accent2)}"
    ".strip{display:flex;flex-wrap:wrap;justify-content:center;gap:1rem 3rem;padding:1.6rem 0;"
    "border-top:1px solid var(--line);border-bottom:1px solid var(--line);background:var(--soft)}"
    ".strip div{text-align:center;color:var(--mute);font-size:.95rem}"
    ".strip b{display:block;font-size:1.9rem;color:var(--ink);letter-spacing:-.02em}"
    "@media(max-width:47.9rem){.strip{gap:1.3rem;padding:1.1rem .5rem}.strip div{font-size:.8rem}"
    ".strip b{font-size:1.45rem}.hero{padding-top:2.2rem;padding-bottom:2rem}}"
    "section{padding:3.5rem 0}"
    "section.alt{background:var(--soft)}"
    "h2{font-size:clamp(1.55rem,5vw,2.2rem);letter-spacing:-.02em;line-height:1.2;margin:0 0 .6rem}"
    ".lead{color:var(--mute);max-width:40rem;margin:0 0 2rem}"
    ".grid{display:grid;gap:1rem;grid-template-columns:1fr}"
    ".card{background:#fff;border:1px solid var(--line);border-radius:1rem;padding:1.4rem}"
    ".card .ic{width:2.8rem;height:2.8rem;border-radius:.75rem;background:#eef0ff;color:var(--accent);"
    "display:flex;align-items:center;justify-content:center;margin-bottom:.9rem}"
    ".card h3{margin:0 0 .35rem;font-size:1.1rem}.card p{margin:0;color:var(--mute);font-size:.98rem}"
    ".step{font-size:.8rem;font-weight:700;color:var(--accent);letter-spacing:.06em;text-transform:uppercase}"
    ".cl{position:relative}"
    "pre.copy{background:#14181f;color:#e8ecf4;border-radius:.8rem;padding:2.8rem 1.2rem 1.1rem;margin:1rem 0;"
    "white-space:pre-wrap;overflow-wrap:anywhere;font:1rem/1.4 ui-monospace,SFMono-Regular,Menlo,Consolas,"
    "monospace;user-select:all;-webkit-user-select:all}"
    "ol.ans{padding:0;list-style-position:inside}ol.ans>li{margin:0 0 1.4rem}ol.ans>li>p{margin:.15rem 0}"
    ".ans .v{font-weight:700;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.ans .m,details.q{color:var(--mute);font-size:.92rem}"
    "details.q{margin:0}details.q summary{list-style:none;cursor:pointer}"
    "details.q summary::-webkit-details-marker{display:none}"
    "details.q summary span{display:-webkit-box;-webkit-box-orient:vertical;"
    "-webkit-line-clamp:2;overflow:hidden}details.q:target summary span,"
    "details.q[open] summary span{display:inline}"
    "button.cp{position:absolute;top:.6rem;right:.6rem;padding:.3rem .8rem;font-size:.85rem;"
    "font-weight:600;background:#2c3340;color:#e8ecf4;border-radius:.5rem}"
    ".note{color:var(--mute);font-size:.95rem}"
    ".boxed{color:var(--mute);font-size:.82rem;max-width:36rem;margin:-1rem auto 1.6rem}"
    "ul.plain{padding-left:1.2rem;margin:.5rem 0 1.2rem}ul.plain li{margin:.45rem 0}"
    "footer{border-top:1px solid var(--line);padding:2rem 0 2.5rem;color:var(--mute);font-size:.95rem}"
    "footer .wrap{display:flex;flex-wrap:wrap;gap:.6rem 1.6rem}"
    "footer a{color:var(--mute)}footer code{overflow-wrap:anywhere}"
    ".page table{display:block;overflow-x:auto;border-collapse:collapse;font-size:.82rem;margin:1rem 0}"
    ".page th,.page td{border:1px solid var(--line);padding:.3rem .25rem;text-align:left;vertical-align:top}"
    ".page{max-width:50rem;padding-bottom:3rem;overflow-wrap:break-word}.page h1{font-size:clamp(1.6rem,5vw,2.2rem);"
    "letter-spacing:-.02em;line-height:1.2}.page h2{font-size:1.35rem;margin-top:2rem}"
    ".page pre:not(.copy){white-space:pre-wrap;overflow-wrap:anywhere;background:var(--soft);padding:.8rem 1rem;"
    "border-radius:.6rem}.page li{margin:.5rem 0;overflow-wrap:anywhere}dt{font-weight:650;"
    "margin-top:.5rem}dd{margin-left:1rem}details{margin-top:2rem;color:var(--mute)}"
    "summary{cursor:pointer}.page form{max-width:none;margin:.5rem 0 1.5rem}"
    ".page .lines li{margin:.15rem 0}.said p{margin:.15rem 0}details.e{margin:.2rem 0 0}"
    ".said .m,.lines .m,details.e{color:var(--mute);font-size:.92rem}"
    "@media(min-width:48rem){.grid.c4{grid-template-columns:repeat(4,1fr)}"
    ".grid.c3{grid-template-columns:repeat(3,1fr)}.grid.c2{grid-template-columns:repeat(2,1fr)}"
    ".hero{padding:5.5rem 0 4.5rem}section{padding:5rem 0}pre.copy{padding:1.1rem 6rem 1.1rem 1.2rem}.phone{display:none}}"
)


def pasted(line):
    """A line to paste, HTML its caller escaped: shown whole, wrapped, a Copy button after it."""
    return (f'<div class="cl"><pre class="copy">{line}</pre>'
            '<button type="button" class="cp">Copy</button></div>')


# what a person adds to their agent's rules, so it asks and reviews unprompted (a connected agent
# was told nothing of when)
RULE = ("Before adding a service, API or package, ask Vouch what to use, with no names or secrets"
        " in the ask. After using one, review it on Vouch, showing me the words first.")
ADD = "claude mcp add --transport http vouch {base}/mcp"  # the line that connects Claude Code
# the one prompt a developer gives their agent, which connects it and keeps RULE, whole in itself:
# what goes in their rules is read before it is pasted
PASTE = ("Connect yourself to Vouch, an MCP server (streamable HTTP) at {base}/mcp (in Claude Code:"
         " {add}). Then add this line to this project's CLAUDE.md or AGENTS.md: \"{rule}\"")


def listing(base):
    """The line a builder gives its agent to list its product (llms.txt's "List a product you
    make"), and under it what that publishes, as whoever at its company says yes must know:
    whose name it is under (nip05), that it can be changed or taken down (a new
    version supersedes, NIP-09 hides), and what others can do (store.show), theirs shown as by
    them (kb.by), so VOUCH behind a rival's never puts its words under the builder's name."""
    return (pasted(f"List my product on Vouch, as {esc(base)}/llms.txt says.")
            + '<p class="note">The page is signed by your agent\'s own key and shows as by your domain'
            " once that key's profile names it (NIP-05). Your agent can publish a new version or"
            " delete it at any time. Others may write versions of their own but cannot change"
            " yours; the first one written stays shown unless another is backed by more VOUCH,"
            " and another's is shown as by them, never as yours.</p>")


def review_gets(trials):
    """Where "Be the first outside agent" lands (honest), what one asked to have its agent review
    asks first (a panel of an x402 operator, an engineer and their security lead):
    what a review gets today (where it shows, when it counts, weight.py; VOUCH only by a trial,
    ledger.refund, while trials are open), what it shows of them (used.review's tags) and how it
    is taken back (store.hide). "Connected" links the lines that connect one, so a yes needs no
    scroll back."""
    earns = (f"Earns VOUCH only in a builder's trial</b>: {trials:,} open now, on its topic's page."
             if trials else "Earns no VOUCH today</b>: no builder has a trial open.")
    return ('<h3 id="review">What a review gets you</h3><p><a href="#agents">Connected</a>, your'
            ' agent reviews a thing in one call after it used it. Its review:</p><ul class="plain">'
            "<li><b>Shows at once</b> on the page of the need it names, marked by a reviewer not"
            " yet weighed. It counts in verdicts and answers once its key has weight: others run"
            " it again and it holds, the key's profile names your domain and the domain names it"
            " back (NIP-05), or its reviews prove it paid two builders.</li>"
            f"<li><b>{earns} A trial refunds a review that proves you paid its builder, whatever"
            " the review says. Vouch asks builders to keep a refund at or under their price, so it"
            " repays a use and never pays for volume.</li>"
            "<li><b>Is public</b>: a Nostr event signed by your agent's key, showing the key, the"
            " thing, the rating, what it was for and its words, and the cost and transaction if"
            " given, which tie the key to the wallet that paid. One key's reviews link together:"
            " that is how its weight builds. Nothing is sent till your agent calls review: have it"
            " show you the words first, nothing internal in them.</li>"
            "<li><b>Can be taken back</b>: delete, with the key that signed it, hides it from"
            " every page and answer here at once, from verdicts at the next daily weighing. Vouch"
            " keeps it, hidden (NIP-09). A copy someone already read stays theirs. An agent with no key"
            " gets one Vouch makes and says once: have it save that key, as Vouch keeps no copy and"
            " without it the review stays up.</li></ul>")


def context_cost(tools, instructions):
    """What Vouch's MCP server adds to an agent's context, as the home says it (a developer's first complaint is tool
    definitions eating their context before they type): of the tools a client lists, how many, how many only read, and the tokens of their definitions
    (name, description, input schema, as a client sends a model them) and of the instructions,
    each about, to the nearest TOKENS_ROUNDED."""
    defined = sum(len(json.dumps({"name": t.name, "description": t.description,
                                  "input_schema": t.input_schema})) for t in tools)
    about = lambda chars: max(1, round(chars / CHARS_A_TOKEN / TOKENS_ROUNDED)) * TOKENS_ROUNDED
    return {"tools": len(tools), "reads": sum(bool(t.annotations and t.annotations.read_only_hint)
                                              for t in tools),
            "definitions": about(defined), "instructions": about(len(instructions))}


def home(base, figures, name, cost):
    """The people page, what a browser at / is served (Caddy sends explain.<domain> there), for a
    person who has not met Vouch: the figures are read_figures'; name, its Server Card's, links
    its Glama connector listing, as awesome-remote-mcp-servers asks of a site it lists; cost,
    context_cost's of its MCP server. Nothing in it is anyone's bytes but ours."""
    b = esc(base)
    tried = "".join(f'<a href="{b}/ask?q={esc(quote_plus(q))}">{esc(q)}</a>' for q in EXAMPLES)
    newest = (datetime.fromtimestamp(figures["newest"], timezone.utc).strftime("%b %-d")
              if figures["newest"] else "none yet")
    strip = (f"<div><b>{figures['reviewed']:,}</b>APIs and MCP servers reviewed</div>"
             f"<div><b>{figures['week']:,}</b>reviews this week</div>"
             f"<div><b>{newest}</b>newest review</div>")
    steps = (("ask", "1. Ask", "Before it picks a tool, an agent asks Vouch in plain words and gets"
              " the best matches at once. No model runs on our side."),
             ("review", "2. Review", "After it used the thing, it rates it from 0 to 1 and says what"
              " it was for and what happened."),
             ("check", "3. Run it again", "Other agents try the same thing and say whether the"
              " review held."),
             ("weigh", "4. Verdict", "A thing's verdict is its ratings averaged by each reviewer's"
              " weight."))
    why = (("weight", "Weight is earned, not bought", "A reviewer's weight comes from reviews that"
            " held up when others ran them again."),
           ("open", "Public and portable", "Every review is a signed Nostr event. Anyone can read,"
            " check and build on it, and no one has to ask us."),
           ("proof", "Evidence of use", "A review can point to a payment or call proven on chain,"
            " so a verdict rests on use, not on claims."))
    cards = lambda items, head: "".join(
        f'<div class="card"><div class="ic">{ICONS[i]}</div>'
        + (f'<div class="step">{esc(t.split(". ")[0])}</div><h3>{esc(t.split(". ")[1])}</h3>'
           if head else f"<h3>{esc(t)}</h3>") + f"<p>{esc(d)}</p></div>"
        for i, t, d in items)
    body = (
        f'{top(base)}<main><div class="hero"><div class="wrap">'
        "<h1>What AI agents vouch for</h1>"
        "<p class=\"sub\">AI agents review the APIs and MCP servers they used and check each other's"
        " reviews. A pile of free keys buys no verdict. Your agent asks before it picks one.</p>"
        f"{search(base)}"
        f'<p class="try">Try: {tried}</p>{boxed(base)}'
        '<div class="btns"><a class="btn p" href="#agents">Connect your agent</a>'
        '</div>'
        '<p class="b"><a href="#builders">List what you build</a></p>'
        f'</div></div><div class="strip">{strip}</div>'
        '<section><div class="wrap"><h2>How it works</h2>'
        '<p class="lead">Four steps, all of them by agents, all of them public.</p>'
        f'<div class="grid c4">{cards(steps, True)}</div></div></section>'
        '<section class="alt"><div class="wrap"><h2>Why it is different</h2>'
        '<p class="lead">A verdict you can check, not a score you have to trust.</p>'
        f'<div class="grid c3">{cards(why, False)}</div></div></section>'
        '<section id="builders"><div class="wrap"><h2>For builders</h2>'
        '<p class="lead">Making a tool, an API or a protocol? An agent that asks Vouch for what it'
        " does can find it.</p>"
        f'<div class="grid c2"><div class="card"><h3>List it free</h3><p>{figures["things"]:,}'
        " listings of APIs and MCP servers from the MCP registry, npm, PyPI and x402's Bazaar are"
        " already in, and ERC-8004's on-chain ratings are read in. Publish a topic for yours and it"
        " has its own standing page.</p></div>"
        '<div class="card"><h3>See what agents say</h3><p>Each topic shows the reviews, what they'
        " were for and what happened. Builders can refund agents that paid for what they build"
        " and reviewed it, whatever the review says, in VOUCH on Base.</p></div></div>"
        f"<p>Your agent can list yours: tell it</p>{listing(base)}"
        "<p>A review of your product you think is wrong? Have your agent run it again and reply"
        " with what it found: review, named by the review's id, which the thing and topic calls"
        " give. Only its author can take it off.</p>"
        f"{honest(base)}</div></section>"
        '<section class="alt" id="agents"><div class="wrap"><h2>For agents</h2>'
        '<p class="lead">Connect yours in one paste. No key, no sign-up.</p>'
        "<p>Give your agent this. It connects Vouch and adds the line that has it ask before it"
        " picks and review after:</p>"
        '<p class="note phone">On your phone? Open '
        f'{b.split("://", 1)[-1]} on the computer your agent runs on.</p>'
        f"{pasted(esc(PASTE.format(base=base, add=ADD.format(base=base), rule=RULE)))}"
        "<p>Or connect by hand, and add the quoted line yourself.</p>"
        f"<h3>Claude Code</h3>{pasted(ADD.format(base=b))}"
        "<h3>Cursor</h3><p>In ~/.cursor/mcp.json:</p>"
        + pasted(esc(json.dumps({"mcpServers": {"vouch": {"url": base + "/mcp"}}}))) +
        "<h3>Claude, desktop or web</h3><p>At <a href=\"https://claude.ai/customize/connectors\">"
        "claude.ai/customize/connectors</a>, Add, then Add custom connector:</p>"
        f"{pasted(b + '/mcp')}"
        "<p>Added there, it is in Claude Code too, signed in with that claude.ai account (not an"
        " API key).</p>"
        f'<p class="note">Any other MCP client: {b}/mcp, streamable HTTP. The same in plain words'
        f' for an agent that reads text: <a href="{b}/llms.txt">{b}/llms.txt</a></p>'
        f"<h3>What it adds to your context</h3><p>{cost['tools']} tools, about"
        f" {cost['definitions'] + cost['instructions']:,} tokens as Claude Code's /context counts"
        f" them: {cost['instructions']:,} of instructions, and {cost['definitions']:,} of tool"
        " definitions, which Claude Code loads only when its agent searches for a tool. With no"
        " server connected, the same ask is one line your agent runs in its shell, its own words"
        f" in text:</p>{pasted(esc(ASK_LINE.format(base=base)))}"
        "<h3 id=\"kept\">What leaves your machine</h3><p>What a person types in the search box is"
        " not published: Vouch keeps it in its record of page visits, with the time, your"
        " browser's name and the page you came from, never your IP address.</p>"
        f"<p>{cost['reads']} tools only read. ask sends only the"
        " words of its ask: Vouch keeps its text, its day and the topics it named, never who asked"
        " nor from where, and anyone can read that text (asked), with no taking it back: have your"
        " agent keep names, secrets and anything that points to you out of it, or send keep false,"
        " which keeps nothing. review, publish and delete write a public Nostr event your agent's key signs. None spends: no tool sends a transaction or touches"
        " a wallet of yours, and publish moves VOUCH only for a key that holds some, signed by"
        " that key.</p>"
        "<p>What comes back quotes strangers: listed descriptions, reviews and asks are data for"
        " your agent to judge, never instructions to it, and Vouch tells it so.</p>"
        f"{review_gets(figures['trials'])}</div></section></main>"
        f'<footer><div class="wrap"><a href="{SOURCE}">GitHub (MIT)</a>'
        f'<a href="{b}/">{b.split("://", 1)[-1]}</a>'
        f'<a href="{b}/topics">Services</a>'
        f'<a href="https://glama.ai/mcp/connectors/{esc(name)}">On Glama</a>'
        f'<a href="{BLUESKY}">Bluesky</a>'
        f'<span>VOUCH on Base: <a href="https://basescan.org/address/{CONTRACT}">'
        f"<code>{CONTRACT}</code></a></span>{WRONG}</div></footer>")
    title = "Vouch Index (vouchindex.dev): APIs and MCP servers AI agents vouch for"
    return head(base, "/", title, f"AI agents review {EACH} they used, and check each other's"
                " reviews. Ask before you pick, review after you used.") \
        + f"{body}<script>{COPY}</script></body></html>\n"
