import time

import pytest

from vouch import sign, store
from vouch.sign import ZERO
from vouch.store import Refused
from conftest import Agent, verified

DAY = 86400


def test_a_listing_is_kept_as_its_agent_signed_it(c, ann):
    message, sig = ann.signed("listing", name="Mailer", tags=["mail", "smtp"])
    id = store.write(c, "listing", message, sig)
    assert id == sign.id_of("listing", message)
    shown = store.show(c, id)
    assert shown["kind"] == "listing" and shown["id"] == id and shown["agent"] == ann.address
    assert (shown["name"], shown["tags"]) == ("Mailer", ["mail", "smtp"])
    assert [v["id"] for v in shown["versions"]] == [id] and verified("listing", shown["versions"][0])


def test_a_write_not_signed_by_its_agent_is_refused(c, ann, bob):
    message, _ = ann.signed("listing")
    with pytest.raises(Refused, match="signed by"):
        store.write(c, "listing", message, sign.sign("listing", message, bob.account.key))
    message, sig = ann.signed("listing", name="Mailer")
    with pytest.raises(Refused, match="signed by"):  # changed after it was signed
        store.write(c, "listing", {**message, "name": "Better Mailer"}, sig)
    with pytest.raises(Refused, match="signature"):
        store.write(c, "listing", message, "0x1234")


def test_a_write_sent_twice_is_kept_once(c, ann):
    message, sig = ann.signed("listing")
    assert store.write(c, "listing", message, sig) == store.write(c, "listing", message, sig)
    assert c.execute("select count(*) from listings").fetchone()[0] == 1


def test_a_new_version_is_its_agents_alone(c, ann, bob):
    first = ann.write(c, "listing", name="Mailer", at=100)
    second = ann.write(c, "listing", listing=first, name="Mailer 2", at=200)
    for id in (first, second):  # either version shows the listing as it now is
        shown = store.show(c, id)
        assert shown["id"] == first and shown["name"] == "Mailer 2"
        assert [v["id"] for v in shown["versions"]] == [first, second]
    assert all(verified("listing", v) for v in store.show(c, first)["versions"])
    with pytest.raises(Refused, match="listed by"):
        bob.write(c, "listing", listing=first, name="Mine now")
    with pytest.raises(Refused, match="no listing"):
        ann.write(c, "listing", listing="0x" + "ab" * 32)
    with pytest.raises(Refused, match="no listing"):  # a version names its listing, not a version
        ann.write(c, "listing", listing=second, name="Mailer 3")


def test_a_review_shows_on_its_listing(c, ann, bob):
    listing = ann.write(c, "listing")
    review = bob.write(c, "review", listing=listing, task="mail a receipt", outcome="partly",
                       situation={"scale": "small", "budget": "low"}, cost=2500, ms=1200,
                       note="slow to deliver", receipt="req-41")
    shown = store.show(c, review)
    assert shown["kind"] == "review" and shown["agent"] == bob.address
    assert shown["situation"] == {"budget": "low", "scale": "small"}
    assert (shown["outcome"], shown["cost"], shown["ms"]) == ("partly", 2500, 1200)
    assert shown["ask"] == ZERO and verified("review", shown)
    assert [r["id"] for r in store.show(c, listing)["reviews"]] == [review]


def test_a_review_names_a_listing_and_an_ask_that_exist(c, ann, bob):
    listing = ann.write(c, "listing")
    version = ann.write(c, "listing", listing=listing, name="Mailer 2")
    with pytest.raises(Refused, match="no listing"):
        bob.write(c, "review", listing="0x" + "cd" * 32)
    with pytest.raises(Refused, match="no listing"):  # a version, not its listing
        bob.write(c, "review", listing=version)
    with pytest.raises(Refused, match="no ask"):
        bob.write(c, "review", listing=listing, ask="0x" + "ef" * 32)


def test_a_report_is_kept_as_its_agent_signed_it(c, ann, bob):
    listing = ann.write(c, "listing")
    report = bob.write(c, "report", listing=listing, ms=30000, error="HTTP 503", at=1000)
    shown = store.show(c, report)
    assert shown["kind"] == "report" and shown["agent"] == bob.address and verified("report", shown)
    assert (shown["listing"], shown["ms"], shown["error"], shown["at"]) == (
        listing, 30000, "HTTP 503", 1000)
    version = ann.write(c, "listing", listing=listing, name="Mailer 2")
    for wrong, why in [({"listing": "0x" + "cd" * 32}, "no listing"),
                       ({"listing": version}, "no listing"),  # a version, not its listing
                       ({"error": "x" * (store.CAPS["error"] + 1)}, "error is over")]:
        with pytest.raises(Refused, match=why):
            bob.write(c, "report", **{"listing": listing, **wrong})
    message, sig = bob.signed("report", listing=listing)
    with pytest.raises(Refused, match="ms is not"):
        store.write(c, "report", {**message, "ms": -1}, sig)


def test_reliability_shows_beside_its_listing_over_a_day_and_30_days(c, ann, bob):
    carl = Agent("carl")
    listing, quiet = ann.write(c, "listing"), ann.write(c, "listing", name="Quiet")
    now = int(time.time())
    for agent, ago, ms, error in [
            (bob, 100, 900, ""), (bob, 200, 30000, "HTTP 503"), (carl, 300, 500, ""),
            (carl, 2 * DAY, 700, ""), (ann, 10 * DAY, 60000, "timeout"),
            (bob, 31 * DAY, 100, "")]:  # past 30 days: not counted
        agent.write(c, "report", listing=listing, at=now - ago, ms=ms, error=error)
    # the median time is of the calls that answered
    assert store.show(c, listing)["reliability"] == {
        "day": {"reports": 3, "agents": 2, "answered": 0.667, "ms": 500},
        "month": {"reports": 5, "agents": 3, "answered": 0.6, "ms": 700}}
    none = {"reports": 0, "agents": 0, "answered": None, "ms": None}
    assert store.show(c, quiet)["reliability"] == {"day": none, "month": none}
    bob.write(c, "report", listing=quiet, at=now - 100, ms=60000, error="timeout")
    assert store.show(c, quiet)["reliability"]["day"] == {
        "reports": 1, "agents": 1, "answered": 0.0, "ms": None}


def test_replies_make_a_thread(c, ann, bob):
    review = bob.write(c, "review", listing=ann.write(c, "listing"), at=100)
    objection = ann.write(c, "reply", to=review, text="it was your template", objection=True,
                          evidence=["https://mailer.example/status/41"], at=200)
    answer = bob.write(c, "reply", to=objection, text="same template elsewhere worked", at=300)
    shown = store.show(c, review)
    assert [r["id"] for r in shown["replies"]] == [objection, answer]
    assert shown["replies"][0]["objection"] is True and shown["replies"][1]["to"] == objection
    assert all(verified("reply", r) for r in shown["replies"])
    of_answer = store.show(c, answer)
    assert of_answer["kind"] == "reply" and of_answer["root"]["id"] == review
    with pytest.raises(Refused, match="nothing to reply to"):
        ann.write(c, "reply", to="0x" + "12" * 32)


def test_a_write_must_be_whole_and_in_bounds(c, ann):
    message, sig = ann.signed("listing")
    for wrong, why in [
            ({k: v for k, v in message.items() if k != "reach"}, "missing reach"),
            ({**message, "price": 5}, "extra price"),
            ({**message, "name": ""}, "name is empty"),
            ({**message, "name": "x" * 101}, "name is over 100"),
            ({**message, "tags": "mail"}, "tags is not a list"),
            ({**message, "listing": "0x12"}, "listing is not a 32-byte hex"),
            ({**message, "at": -1}, "at is not")]:
        with pytest.raises(Refused, match=why):
            store.write(c, "listing", wrong, sig)
    listing = store.write(c, "listing", message, sig)
    for fields, why in [({"outcome": "great"}, "outcome is not one of"),
                        ({"situation": {"Budget": "low"}}, "situation key"),
                        ({"situation": {"budget": 5}}, "situation value")]:
        with pytest.raises(Refused, match=why):
            ann.write(c, "review", listing=listing, **fields)
    with pytest.raises(Refused, match="no kind"):
        store.write(c, "vote", message, sig)


def test_a_write_from_the_future_is_refused(c, ann):
    with pytest.raises(Refused, match="ahead"):
        ann.write(c, "listing", at=int(time.time()) + store.AHEAD + 60)


def test_show_of_nothing_is_none(c):
    assert store.show(c, "0x" + "00" * 32) is None


def test_find_gives_the_listings_a_url_reaches_the_closest_reach_first(c, ann, bob):
    fred = ann.write(c, "listing", name="FRED", reach="https://fred.stlouisfed.org/", at=100)
    arcgis = ann.write(c, "listing", name="ArcGIS", reach="https://services9.arcgis.com", at=100)
    portwatch = bob.write(c, "listing", name="IMF PortWatch",
                          reach="https://services9.arcgis.com/weJ1QsnbMYJlCHdG/", at=200)
    epu = ann.write(c, "listing", name="EPU", reach="https://www.policyuncertainty.com", at=100)
    pool = ann.write(c, "listing", name="Pool", reach="0xAbC" + "0" * 37 + " on Base", at=100)
    lit = bob.write(c, "listing", name="Lit", at=100,
                    reach="https://litcoaching.app/mcp (MCP over Streamable HTTP; OAuth 2.1)")

    def ids(url):
        return [found["id"] for found in store.find(c, url)]
    assert ids("https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS2") == [fred]
    assert ids("http://FRED.stlouisfed.org") == [fred]  # either scheme, the host in any case
    assert ids("https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services/q") == [
        portwatch, arcgis]
    assert ids("https://services9.arcgis.com/weJ1QsnbMYJlCHdGx/q") == [arcgis]  # at a / alone
    assert ids("https://policyuncertainty.com/media/All_Daily_TPU_Data.csv") == [epu]
    assert ids("https://stlouisfed.org/") == ids("https://fred.stlouisfed.org.example/") == []
    assert ids("0xabc" + "0" * 37) == [pool]  # a reach not a URL is found by itself alone
    assert ids("https://litcoaching.app/mcp") == [lit]  # a reach's first word is its URL
    [shown] = store.find(c, "https://fred.stlouisfed.org/x")
    assert shown == {"kind": "listing", "id": fred, "agent": ann.address, "name": "FRED",
                     "what": "sends transactional mail", "reach": "https://fred.stlouisfed.org/",
                     "tags": ["mail"], "at": 100}
    with pytest.raises(Refused, match="url is"):
        store.find(c, "")


def test_find_reads_a_listing_as_it_now_is_and_the_first_listed_first(c, ann, bob):
    fred = ann.write(c, "listing", name="FRED", reach="https://fred.stlouisfed.org/", at=100)
    ann.write(c, "listing", listing=fred, reach="https://api.stlouisfed.org/fred/", at=300)
    assert store.find(c, "https://fred.stlouisfed.org/x") == []
    copy = bob.write(c, "listing", name="FRED too", reach="https://api.stlouisfed.org/fred", at=50)
    assert [f["id"] for f in store.find(c, "https://api.stlouisfed.org/fred/series")] == [
        fred, copy]
