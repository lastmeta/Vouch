"""Identities' keys in the key file of the machine that signs: VOUCH_KEY_<NAME>, a secp256k1
secret that is both the identity's Nostr key (its x-only pubkey) and its Ethereum key (its address
on any EVM chain)."""
import fcntl
import os
import re
from pathlib import Path

from coincurve import PrivateKey
from eth_account import Account

from vouch import nostr

KEYS = Path.home() / ".config/agent-keys/keys.env"  # on this box its one key file (/code/CLAUDE.md)
UNMADE = ("vouch", "weight")  # Vouch's key and the weight key, never made by what signs as either:
# one made where a server runs goes with its container, and the next signs as someone else
NAME = re.compile(r"[a-z0-9-]+")  # a name spelled one way, so its key's variable is its alone


def secret(name, make=True):
    """The identity's secret, VOUCH_KEY_<NAME>: the environment's, as a server's .env gives
    Vouch's, or else the key file's, made there on first use (mode 600) but for a name of UNMADE;
    with make false, None till then, as a check that only reads makes none. Its variable is the
    name in capitals, - as _: a name not of NAME, which would share another's, is a ValueError."""
    if not NAME.fullmatch(name):
        raise ValueError(f"no name {name!r}: a name is a-z, 0-9 and -, so no two share a key")
    var = "VOUCH_KEY_" + name.upper().replace("-", "_")
    if given := os.environ.get(var):
        return given
    make = make and name not in UNMADE
    if not make and not KEYS.exists():
        return None
    KEYS.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(KEYS, os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o600)
    with open(fd, "a+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)  # two first uses at once make one key
        f.seek(0)
        text = f.read()
        if found := re.search(rf"^{var}=(\S+)\s*$", text, re.M):
            return found[1]
        if not make:
            return None
        made = "0x" + PrivateKey().secret.hex()
        f.write(("\n" if text and not text.endswith("\n") else "") + f"{var}={made}\n")
        return made


def missing(name):
    """What is said where a name of UNMADE has no key."""
    return f"No {name} key: VOUCH_KEY_{name.upper()} in the environment or the key file"


def identity(name, key):
    """What one key is to the world: its Nostr pubkey, as hex and npub, and its Ethereum address."""
    pub = nostr.pubkey(key)
    return {"name": name, "pubkey": pub, "npub": nostr.npub(pub),
            "address": Account.from_key(key).address}
