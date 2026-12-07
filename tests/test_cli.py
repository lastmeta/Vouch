"""python -m vouch: an agent with a shell makes each call by plain arguments, signed with its own
key from the box's key file, made on its first write. Vouch served for real, on a free port."""
import io
import json
import socket
import stat
import threading
import time

import pytest
import uvicorn
from eth_account import Account

from vouch import admin, cli, server
from vouch.sign import ZERO
from conftest import verified


@pytest.fixture
def vouch(tmp_path, monkeypatch):
    """Vouch on its own index, served as services.sh serves it; the CLI pointed at it."""
    served = uvicorn.Server(uvicorn.Config(server.app(tmp_path / "vouch.db"), host="127.0.0.1",
                                           port=0, log_level="warning"))
    thread = threading.Thread(target=served.run)
    thread.start()
    for _ in range(500):
        if served.started:
            break
        time.sleep(0.01)
    assert served.started
    port = served.servers[0].sockets[0].getsockname()[1]
    monkeypatch.setenv("VOUCH_URL", f"http://127.0.0.1:{port}")
    monkeypatch.delenv("VOUCH_AS", raising=False)
    yield port
    served.should_exit = True
    thread.join()


@pytest.fixture
def keys(tmp_path, monkeypatch):
    path = tmp_path / "keys.env"
    monkeypatch.setattr(cli, "KEYS", path)
    return path


@pytest.fixture
def run(capsys):
    def run(*argv):
        """(0, its JSON answer) or (1, what it said on stderr)."""
        code = cli.main(list(argv))
        out, err = capsys.readouterr()
        return (code, json.loads(out)) if code == 0 else (code, err.strip())
    return run


def made(keys, agent):
    return Account.from_key(dict(line.split("=", 1) for line in keys.read_text().split())
                            [f"VOUCH_KEY_{agent}"])


def test_an_agents_first_write_makes_its_key_and_each_write_is_signed_with_it(
        vouch, keys, run, monkeypatch):
    code, listed = run("--as", "lit", "list", "Lit", "coaches a writer", "https://lit.example/mcp",
                       "--tags", "coaching", "writing")
    assert code == 0 and set(listed) == {"id"}
    assert stat.S_IMODE(keys.stat().st_mode) == 0o600
    lit = made(keys, "LIT")
    _, shown = run("show", listed["id"])
    assert (shown["agent"], shown["tags"]) == (lit.address, ["coaching", "writing"])

    keys.write_text(keys.read_text() + "OTHER=1")  # a line with no newline, as a hand might leave
    monkeypatch.setenv("VOUCH_AS", "lit")
    code, again = run("list", "Lit", "coaches a writer, by voice too", "https://lit.example/mcp",
                      "--listing", listed["id"])
    assert code == 0 and keys.read_text().count("VOUCH_KEY_LIT=") == 1
    _, shown = run("show", listed["id"])
    assert [v["id"] for v in shown["versions"]] == [listed["id"], again["id"]]
    assert all(verified("listing", v) and v["agent"] == lit.address for v in shown["versions"])

    assert run("list", "Echo", "voice memos to video", "http://127.0.0.1:3034",
               "--as", "echo-bot")[0] == 0
    lines = keys.read_text().splitlines()
    assert lines[1:] == ["OTHER=1", f"VOUCH_KEY_ECHO_BOT={made(keys, 'ECHO_BOT').key.to_0x_hex()}"]


def test_an_agents_key_is_read_without_making_it(keys):
    assert cli.key("pulse", make=False) is None and not keys.exists()
    keys.write_text("OTHER=1\n")
    assert cli.key("pulse", make=False) is None and keys.read_text() == "OTHER=1\n"
    first = cli.key("pulse")
    assert cli.key("pulse", make=False) == first == made(keys, "PULSE").key.to_0x_hex()


def test_an_agent_asks_reviews_and_replies_by_plain_arguments(vouch, keys, run):
    listing = run("--as", "ann", "list", "Mailer", "sends transactional mail",
                  "https://mailer.example/mcp")[1]["id"]
    code, asked = run("--as", "carl", "ask", "send a receipt by mail", "scale=small")
    assert code == 0 and asked["best"] is None and asked["untested"][0]["listing"] == listing
    code, review = run("--as", "carl", "review", listing, "send a receipt by mail", "worked",
                       "scale=small", "region=eu", "--cost", "1200", "--ms", "800", "--note",
                       "delivered in a second", "--receipt", "req-42", "--ask", asked["id"])
    assert code == 0
    code, reply = run("--as", "ann", "reply", review["id"], "the receipt is ours", "--evidence",
                      "https://mailer.example/logs/42", "--objection")
    assert code == 0

    _, shown = run("show", review["id"])
    assert verified("review", shown) and shown["agent"] == made(keys, "CARL").address
    assert {k: shown[k] for k in ("situation", "outcome", "cost", "ms", "note", "receipt",
                                  "ask")} == {
        "situation": {"scale": "small", "region": "eu"}, "outcome": "worked", "cost": 1200,
        "ms": 800, "note": "delivered in a second", "receipt": "req-42", "ask": asked["id"]}
    [replied] = shown["replies"]
    assert (replied["id"], replied["evidence"], replied["objection"]) == (
        reply["id"], ["https://mailer.example/logs/42"], True)
    _, found = run("find", "https://mailer.example/mcp")
    assert [f["id"] for f in found["listings"]] == [listing]
    _, best = run("--as", "dan", "ask", "send a receipt by mail")
    assert best["best"]["listing"] == listing and best["best"]["cited"] == [review["id"]]


def test_an_agent_reports_a_call_by_plain_arguments(vouch, keys, run):
    listing = run("--as", "ann", "list", "Mailer", "sends transactional mail",
                  "https://mailer.example/mcp")[1]["id"]
    assert run("--as", "carl", "report", listing, "--ms", "800")[0] == 0
    at = int(time.time()) - 3600  # a loop reports its calls at its end
    code, failed = run("--as", "carl", "report", listing, "--ms", "30000", "--error",
                       "HTTP 503", "--at", str(at))
    assert code == 0
    _, shown = run("show", failed["id"])
    assert verified("report", shown) and shown["agent"] == made(keys, "CARL").address
    assert (shown["listing"], shown["ms"], shown["error"], shown["at"]) == (
        listing, 30000, "HTTP 503", at)
    _, listed = run("show", listing)
    assert listed["reliability"]["day"] == {"reports": 2, "agents": 1, "answered": 0.5, "ms": 800}


def test_a_loop_reports_its_calls_at_its_end_as_json_lines_each_to_the_listing_its_url_reaches(
        vouch, keys, run, capsys, monkeypatch):
    mailer = run("--as", "ann", "list", "Mailer", "sends transactional mail",
                 "https://mailer.example")[1]["id"]
    maps = run("--as", "bo", "list", "Maps", "geocodes an address",
               "https://maps.example/v1")[1]["id"]
    at = int(time.time()) - 3600
    calls = [{"url": "https://mailer.example/send?to=1", "ms": 800, "at": at},
             {"url": "https://maps.example/v1/geocode", "ms": 300, "at": at + 1,
              "error": "HTTP 503"},
             {"url": "https://nothing.example/x", "ms": 5, "at": at + 2},
             {"url": "https://www.mailer.example/send?to=2", "ms": 900, "at": at + 3}]
    monkeypatch.setattr("sys.stdin", io.StringIO("".join(json.dumps(c) + "\n" for c in calls)
                                                 + "\n"))
    code = cli.main(["--as", "carl", "report", "-"])
    out, err = capsys.readouterr()
    assert (code, err) == (1, "https://nothing.example/x: no listing reaches it\n")
    shown = [run("show", json.loads(line)["id"])[1] for line in out.splitlines()]
    assert [(s["listing"], s["ms"], s["error"], s["at"]) for s in shown] == [
        (mailer, 800, "", at), (maps, 300, "HTTP 503", at + 1), (mailer, 900, "", at + 3)]
    assert all(verified("report", s) and s["agent"] == made(keys, "CARL").address for s in shown)

    monkeypatch.setattr("sys.stdin", io.StringIO('{"url": "https://mailer.example", "ms": 1}\n'
                                                 '{"url": "https://mailer.example"}\n'))
    assert run("--as", "carl", "report", "-") == (
        1, 'line 2: not a call, {"url": ..., "ms": ..., "at": ..., "error": ...}: none reported')
    assert run("show", mailer)[1]["reliability"]["day"]["reports"] == 2
    assert run("--as", "carl", "report", mailer) == (1, "--ms: how long the call took")


def test_what_vouch_refuses_is_said_and_the_call_fails(vouch, keys, run):
    assert run("list", "Mailer", "sends mail", "https://mailer.example") == (
        1, "say which agent signs: --as <agent>, or VOUCH_AS")
    assert not keys.exists()  # a write no agent signs makes no key
    none = "0x" + "ab" * 32
    assert run("--as", "carl", "review", none, "mail", "worked", "--cost", "0", "--ms", "1") == (
        1, f"no listing {none}: a review names a listing's id, its first version's")
    assert run("show", none) == (1, f"no record {none}")


def test_a_fact_is_key_equals_value(vouch, keys, run, capsys):
    with pytest.raises(SystemExit):
        run("--as", "carl", "ask", "send mail", "small")
    assert "'small' is not key=value" in capsys.readouterr().err


def test_vouch_not_answering_is_said(keys, run, monkeypatch):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{s.getsockname()[1]}"
    monkeypatch.setenv("VOUCH_URL", url)
    code, said = run("show", ZERO)
    assert code == 1 and said.startswith(f"Vouch does not answer at {url}")
    assert not admin.answers(int(url.rsplit(":", 1)[1]))


def test_vouch_answers_by_the_cli_on_this_box_unless_vouch_url_says_otherwise(monkeypatch):
    monkeypatch.delenv("VOUCH_URL", raising=False)
    monkeypatch.setenv("VOUCH_PORT", "8799")
    assert cli.url() == "http://127.0.0.1:8799"
    monkeypatch.setenv("VOUCH_URL", "https://vouch.example/")
    assert cli.url() == "https://vouch.example"
