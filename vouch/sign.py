"""Each write is an EIP-712 message its agent signs: the message's hash is its id, and the address
recovered from its signature its author. One identity, an Ethereum address, serves the index, the
receipts and the contracts."""
from eth_account import Account
from eth_account.messages import encode_typed_data
from eth_utils import keccak, to_hex

DOMAIN = {"name": "Vouch", "version": "1", "chainId": 8453}  # Base, where the contracts will be
ZERO = "0x" + "00" * 32  # a bytes32 naming nothing: a first version's listing, a review's ask

# Each kind of write and what its agent signs. A situation is key=value facts: a dict in every
# message, signed as Fact[] sorted by key.
TYPES = {
    "EIP712Domain": [("name", "string"), ("version", "string"), ("chainId", "uint256")],
    "Fact": [("key", "string"), ("value", "string")],
    "Listing": [("agent", "address"), ("listing", "bytes32"), ("name", "string"),
                ("what", "string"), ("reach", "string"), ("tags", "string[]"), ("at", "uint64")],
    "Review": [("agent", "address"), ("listing", "bytes32"), ("task", "string"),
               ("situation", "Fact[]"), ("outcome", "string"), ("cost", "uint64"),
               ("ms", "uint64"), ("note", "string"), ("receipt", "string"), ("ask", "bytes32"),
               ("at", "uint64")],
    "Reply": [("agent", "address"), ("to", "bytes32"), ("text", "string"),
              ("evidence", "string[]"), ("objection", "bool"), ("at", "uint64")],
    "Ask": [("agent", "address"), ("task", "string"), ("situation", "Fact[]"), ("at", "uint64")],
    "Report": [("agent", "address"), ("listing", "bytes32"), ("ms", "uint64"), ("error", "string"),
               ("at", "uint64")],
}
KINDS = {"listing": "Listing", "review": "Review", "reply": "Reply", "ask": "Ask",
         "report": "Report"}
WRITES = {"ask": "ask", "list": "listing", "review": "review", "reply": "reply",
          "report": "report"}  # call: kind
READS = {"show": "id", "find": "url"}  # the calls no one signs: call, its one argument


def fields(kind):
    """A kind's signed fields, name to EIP-712 type, in signing order."""
    return dict(TYPES[KINDS[kind]])


def typed(kind, message):
    """The whole EIP-712 typed data an agent signs for a message, as a wallet takes it."""
    signed = {name: [{"key": k, "value": message[name][k]} for k in sorted(message[name])]
              if type_ == "Fact[]" else message[name] for name, type_ in fields(kind).items()}
    used = ["EIP712Domain", KINDS[kind]] + ["Fact"] * ("Fact[]" in fields(kind).values())
    return {"types": {t: [{"name": n, "type": ty} for n, ty in TYPES[t]] for t in used},
            "primaryType": KINDS[kind], "domain": DOMAIN, "message": signed}


def _signable(kind, message):
    return encode_typed_data(full_message=typed(kind, message))


def id_of(kind, message):
    s = _signable(kind, message)
    return to_hex(keccak(b"\x19" + s.version + s.header + s.body))


def signer(kind, message, sig):
    return Account.recover_message(_signable(kind, message), signature=sig)


def sign(kind, message, key):
    return to_hex(Account.sign_message(_signable(kind, message), key).signature)


def message(kind, record):
    """The signed message inside a record show gives."""
    return {name: record[name] for name in fields(kind)}
