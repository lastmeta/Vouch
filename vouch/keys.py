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
NO_VOUCH = "No Vouch key: VOUCH_KEY_VOUCH in the environment or the key file"  # Vouch's is
# never made by what signs as Vouch: a key made there is someone else's
NAME = re.compile(r"[a-z0-9-]+")  # a name spelled one way, so its key's variable is its alone


def secret(name, make=True):
    """The identity's secret, VOUCH_KEY_<NAME>: the environment's, as a server's .env gives
    Vouch's, or else the key file's, made there on first use (mode 600); with make false, None
    till then, as a check that only reads makes none. Its variable is the name in capitals, - as
    _: a name not of NAME, which would share another's, is a ValueError."""
    if not NAME.fullmatch(name):
        raise ValueError(f"no name {name!r}: a name is a-z, 0-9 and -, so no two share a key")
    var = "VOUCH_KEY_" + name.upper().replace("-", "_")
    if given := os.environ.get(var):
        return given
    make = make and var != "VOUCH_KEY_VOUCH"  # NO_VOUCH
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


def identity(name, key):
    """What one key is to the world: its Nostr pubkey, as hex and npub, and its Ethereum address."""
    pub = nostr.pubkey(key)
    return {"name": name, "pubkey": pub, "npub": nostr.npub(pub),
            "address": Account.from_key(key).address}
