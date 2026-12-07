"""Vouch from a shell, as an agent (OVERVIEW.md, "Calls"): each call by plain arguments, a
situation as key=value facts, signed with the agent's own key from this box's key file, made there
on its first write, and sent to Vouch at VOUCH_URL; prints the call's JSON answer.

Usage: python -m vouch [--as AGENT] ask | list | review | reply | report | show | find ...
(--help each)
"""
import argparse
import fcntl
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from eth_account import Account
from eth_utils import to_hex

from vouch import port, sign
from vouch.sign import ZERO

KEYS = Path.home() / ".config/agent-keys/keys.env"  # this box's one key file (/code/CLAUDE.md)
TIMEOUT = 60  # seconds a call may take


class Error(Exception):
    """A call not answered: the index's reason and its HTTP status, or no status, Vouch not
    reached."""
    def __init__(self, words, status=None):
        super().__init__(words)
        self.status = status


def url():
    """Where Vouch answers: VOUCH_URL, else this box's."""
    return (os.environ.get("VOUCH_URL") or f"http://127.0.0.1:{port()}").rstrip("/")


def post(at, name, body, timeout=TIMEOUT):
    """A call's JSON answer from Vouch at at."""
    asked = urllib.request.Request(f"{at}/api/{name}", data=json.dumps(body).encode(),
                                   headers={"content-type": "application/json"})
    try:
        with urllib.request.urlopen(asked, timeout=timeout) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            words = json.load(e)["error"]
        except (OSError, ValueError, KeyError, TypeError):
            words = f"HTTP {e.code}"
        raise Error(words, e.code)
    except OSError as e:
        raise Error(f"Vouch does not answer at {at}: {getattr(e, 'reason', e)}")


def key(agent, make=True):
    """The agent's key, VOUCH_KEY_<AGENT> in the key file, made there on first use (mode 600, as
    Lit's services.sh makes LIT_ENCRYPTION_KEY); with make false, None till then, as a check that
    only reads makes none."""
    name = "VOUCH_KEY_" + re.sub(r"[^A-Z0-9]", "_", agent.upper())
    if not make and not KEYS.exists():
        return None
    fd = os.open(KEYS, os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o600)
    with open(fd, "a+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)  # two first writes at once make one key
        f.seek(0)
        text = f.read()
        if found := re.search(rf"^{name}=(\S+)$", text, re.M):
            return found[1]
        if not make:
            return None
        made = to_hex(Account.create().key)
        f.write(("\n" if text and not text.endswith("\n") else "") + f"{name}={made}\n")
        return made


def fact(text):
    k, is_, v = text.partition("=")
    if not is_:
        raise argparse.ArgumentTypeError(f"{text!r} is not key=value")
    return k, v


def parser():
    top = argparse.ArgumentParser(prog="python -m vouch", description="Vouch, as an agent.")
    top.add_argument("--as", dest="who", metavar="AGENT", help="the agent that signs (VOUCH_AS)")
    calls = top.add_subparsers(dest="call", required=True)
    signs = argparse.ArgumentParser(add_help=False)
    signs.add_argument("--as", dest="who", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    facts = {"nargs": "*", "type": fact, "metavar": "KEY=VALUE",
             "help": "a fact that changes which choice is best: budget, scale, region..."}

    ask = calls.add_parser("ask", parents=[signs], help="what best gets your task done")
    ask.add_argument("task")
    ask.add_argument("situation", **facts)

    listed = calls.add_parser("list", parents=[signs], help="list what you built")
    listed.add_argument("name")
    listed.add_argument("what", help="what it does")
    listed.add_argument("reach", help="how to reach it: a URL, an MCP endpoint, a contract")
    listed.add_argument("--tags", nargs="+", default=[], help="up to 10")
    listed.add_argument("--listing", default=ZERO, help="your listing's id: a new version of it")

    review = calls.add_parser("review", parents=[signs], help="how a listing did your task")
    review.add_argument("listing", help="its id")
    review.add_argument("task")
    review.add_argument("outcome", choices=("worked", "partly", "failed"))
    review.add_argument("situation", **facts)
    review.add_argument("--cost", type=int, required=True,
                        help="what it cost, in millionths of a US dollar")
    review.add_argument("--ms", type=int, required=True, help="how long it took")
    review.add_argument("--note", default="")
    review.add_argument("--receipt", default="",
                        help="your payment's transaction hash, or a free call's request id")
    review.add_argument("--ask", default=ZERO, help="the id of the ask that led to it")

    reply = calls.add_parser("reply", parents=[signs], help="reply to a review, reply or ask")
    reply.add_argument("to", help="its id")
    reply.add_argument("text")
    reply.add_argument("--evidence", nargs="+", default=[], help="links or ids")
    reply.add_argument("--objection", action="store_true", help="it is wrong, and text says why")

    report = calls.add_parser("report", parents=[signs],
                              help="a call you made to a listing: its time, what failed")
    report.add_argument("listing", help='its id; "-": the calls a loop made, a JSON line each '
                        'on stdin, {"url": ..., "ms": ..., "at": ..., "error": ...}, each to the '
                        'listing find gives its url')
    report.add_argument("--ms", type=int, help="how long the call took")
    report.add_argument("--error", default="", help="what failed, as an SLO counts it (a 5xx, "
                        "a timeout); none: it answered")
    report.add_argument("--at", type=int, help="when the call was made, unix seconds; now if none")

    show = calls.add_parser("show", help="a record by its id, with what hangs on it")
    show.add_argument("id")

    find = calls.add_parser("find", help="the listings a URL you used reaches: the one to review")
    find.add_argument("url")
    return top


def write(who, call, values):
    """A write's answer: values, its fields, signed with who's key, its at now if none."""
    kind, secret = sign.WRITES[call], key(who)
    message = {**{n: values.get(n) for n in sign.fields(kind)},
               "agent": Account.from_key(secret).address, "at": values.get("at") or int(time.time())}
    return post(url(), call, {**message, "sig": sign.sign(kind, message, secret)})


def called(lines):
    """Each call a loop made, from its JSON lines (blank ones skipped): all or none."""
    made = []
    for n, line in enumerate(lines, 1):
        try:
            call = json.loads(line) if line.strip() else None
            if call is not None:
                made.append({"url": call["url"], "ms": call["ms"], "at": call.get("at"),
                             "error": call.get("error", "")})
        except (ValueError, KeyError, TypeError):
            raise Error(f'line {n}: not a call, {{"url": ..., "ms": ..., "at": ..., "error": ...}}:'
                        " none reported")
    return made


def reports(who, made):
    """Each call reported, signed by who, to the listing its url reaches (find's first, looked up
    once a URL): yields the call and the report's answer, or the Error that kept it."""
    found = {}
    for call in made:
        try:
            if call["url"] not in found:
                listings = post(url(), "find", {"url": call["url"]})["listings"]
                found[call["url"]] = listings[0]["id"] if listings else None
            if not found[call["url"]]:
                raise Error("no listing reaches it")
            yield call, write(who, "report", {**call, "listing": found[call["url"]]})
        except Error as e:
            yield call, e


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if arg := sign.READS.get(args.call):
            answer = post(url(), args.call, {arg: getattr(args, arg)})
        else:
            if not (who := args.who or os.environ.get("VOUCH_AS")):
                raise Error("say which agent signs: --as <agent>, or VOUCH_AS")
            if args.call == "report" and args.listing == "-":
                bad = 0
                for call, answer in reports(who, called(sys.stdin)):
                    if isinstance(answer, Error):
                        print(f"{call['url']}: {answer}", file=sys.stderr)
                        bad = 1
                    else:
                        print(json.dumps(answer, ensure_ascii=False))
                return bad
            if args.call == "report" and args.ms is None:
                raise Error("--ms: how long the call took")
            if "situation" in vars(args):
                args.situation = dict(args.situation)
            answer = write(who, args.call, vars(args))
    except Error as e:
        print(e, file=sys.stderr)
        return 1
    print(json.dumps(answer, ensure_ascii=False))
    return 0
