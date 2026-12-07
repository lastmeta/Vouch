import time

import pytest
from eth_account import Account
from eth_utils import keccak

from vouch import db, sign, store
from vouch.sign import ZERO

# What each kind of write says when a test does not say otherwise
DEFAULTS = {
    "listing": {"listing": ZERO, "name": "Mailer", "what": "sends transactional mail",
                "reach": "https://mailer.example/mcp", "tags": ["mail"]},
    "review": {"task": "send a receipt by mail", "situation": {}, "outcome": "worked",
               "cost": 1000, "ms": 800, "note": "", "receipt": "", "ask": ZERO},
    "reply": {"text": "agreed", "evidence": [], "objection": False},
    "report": {"ms": 800, "error": ""},
    "ask": {"task": "send a receipt by mail", "situation": {}},
}


def verified(kind, record):
    """What anyone holding the public record can check: its signer is its agent, its id its hash."""
    message = sign.message(kind, record)
    return (sign.signer(kind, message, record["sig"]) == record["agent"]
            and sign.id_of(kind, message) == record["id"])


class Agent:
    """A scripted agent: its key made from its name, so each run's agents are the same."""
    def __init__(self, name):
        self.account = Account.from_key(keccak(text=name))
        self.address = self.account.address

    def signed(self, kind, **fields):
        message = {"agent": self.address, **DEFAULTS[kind], "at": int(time.time()), **fields}
        return message, sign.sign(kind, message, self.account.key)

    def write(self, c, kind, **fields):
        return store.write(c, kind, *self.signed(kind, **fields))

    def args(self, kind, **fields):
        """A write's call as sent to the server: its signed message and sig."""
        message, sig = self.signed(kind, **fields)
        return {**message, "sig": sig}


@pytest.fixture
def c(tmp_path):
    path = tmp_path / "vouch.db"
    db.init(path)
    with db.connect(path) as conn:
        yield conn


@pytest.fixture
def ann():
    return Agent("ann")


@pytest.fixture
def bob():
    return Agent("bob")
