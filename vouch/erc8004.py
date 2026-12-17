"""ERC-8004 (Trustless Agents), the field's on-chain standard for rating agents, read from the side
of the things Vouch lists, so Vouch weighs the ratings kept there as it weighs its own
(OVERVIEW.md, "The knowledge base"). An agent is an ERC-721 token of an Identity Registry, its
agentURI naming its registration file, whose services name its endpoints. An endpoint's host is
the agent's by the ERC's Endpoint Domain Verification: its
https://{host}/.well-known/agent-registration.json names the agent in its registrations, and the
agent's own file names an endpoint on that host, both ways as NIP-05 has a domain and a key name
each other (nip05.py). Each listed https host is asked AGAIN after, by gather, never on an ask's
path, each answer kept whole (db.py, gathered); an agent so verified is its host's, its things the
listed endpoints its file names there (agents). Only the registries the ERC deploys at one address
on every mainnet count, on a chain Vouch reads (RPC): an agent anyone mints names any endpoint, so
a registration naming another's counts for nothing. Each such agent's feedback in the Reputation
Registry is read whole each pass, kept whole, each starred one a rating of 0 to 1 of its things by
its client's address (rate), weighed by Vouch's rules as its key's where the address is a
weighed key's, else nothing, and said where a thing's verdict is (weight.verdicts, weight.shown)."""
import base64
import binascii
import json
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote, urlsplit

from eth_abi.exceptions import DecodingError

from vouch import chain, nip05, nostr

IDENTITY = "0x8004a169fb4a3325136eb29fa0ceb6d2e539a432"  # the Identity Registry on every mainnet
REPUTATION = "0x8004baa17c55a88189ae136b182e5fda19de9b63"  # and the Reputation Registry
# (erc-8004/erc-8004-contracts' README, read 12-14)
FEEDBACK = "readAllFeedback(uint256,address[],string,string,bool)"  # an agent's feedback, by the
NAMES = ("clients", "feedbackIndexes", "values", "valueDecimals", "tag1s", "tag2s",  # clients
         "revokedStatuses")  # named or all, tags any, revoked included: its lists, as the ERC
TYPES = ("address[]", "uint64[]", "int128[]", "uint8[]", "string[]", "string[]", "bool[]")  # names
STARRED = "starred"  # tag1 of the ERC's quality rating, 0 to 100
RPC = {1: "https://ethereum-rpc.publicnode.com", chain.BASE: chain.RPC[chain.BASE]}  # the chains
# read, each by PublicNode's keyless RPC: Ethereum, where the ERC began, and Base, where most of
# its agents are (agent0's subgraphs, 12-14: 164,576 with feedback on Base, 2,707 on Ethereum)
WELL_KNOWN = "/.well-known/agent-registration.json"
AGAIN = 30 * 86400  # seconds till a host is asked again: a registration changes rarely, and the
# listed hosts are some 73,000 (12-14)
MOST = 64 * 1024  # bytes of a registration read, at the well-known path or the agentURI: the
# ERC's example is under 2 KB
GATEWAYS = ("ipfs.io", "gateway.pinata.cloud", "dweb.link")  # IPFS's keyless path gateways,
# each asked in turn till one answers: each refuses a burst (429, 12-14)
WORKERS = 32  # hosts asked at once: each waits on a host's network, not this box's
AGENT = "Vouch (ERC-8004; vouchindex.dev)"


def ask(host, path, **how):
    """A host's answer to a GET of path, as nip05 asks a domain (nip05.get): its body or None."""
    return nip05.get(host, path, most=MOST, agent=AGENT, **how)


def token_uri(chain_id, agent):
    """An agent's agentURI, its ERC-721 tokenURI, as the Identity Registry on chain_id says it;
    None where it says none (a revert: no such agent). The RPC not read raises OSError."""
    try:
        return chain.call(RPC[chain_id], IDENTITY, "tokenURI(uint256)", agent,
                          returns=("string",))[0]
    except (RuntimeError, DecodingError):
        return None


def reputation(chain_id, signature, *args, returns):
    """A view of the Reputation Registry on chain_id, decoded. Its refusal raises RuntimeError, as
    the RPC's gas cap refuses a history too long for one call (PublicNode's on Base, 12-14: 3,089
    feedbacks read in one, 14,180 not); the RPC not read, or its answer not decoded, OSError."""
    try:
        return chain.call(RPC[chain_id], REPUTATION, signature, *args, returns=returns)
    except DecodingError as e:
        raise OSError(f"{signature}: {e}") from e


def feedback(chain_id, agent, call=reputation):
    """(history, clients unread): an agent's whole feedback, revoked included, as FEEDBACK answers
    it, each list by its NAMES. One call answers most; one refused is read by the agent's clients
    (getClients), each part refused read in two halves, a client whose feedback alone is refused
    left unread (12-14: one agent's 390,890 came from 78 clients, another's 14,180 from 10,701)."""
    def read(clients):
        try:
            return [call(chain_id, FEEDBACK, agent, clients, "", "", True, returns=TYPES)], []
        except RuntimeError:
            clients = clients or list(call(chain_id, "getClients(uint256)", agent,
                                           returns=("address[]",))[0])
            if len(clients) < 2:
                return [], clients
            (a, x), (b, y) = read(clients[:len(clients) // 2]), read(clients[len(clients) // 2:])
            return a + b, x + y

    answers, unread = read([])
    return {name: [v for a in answers for v in a[i]] for i, name in enumerate(NAMES)}, unread


def rating(value, decimals, tag1, revoked):
    """A feedback's rating, 0 to 1: a starred one's value over 100; none for any other, one
    revoked or one outside 0 to 100."""
    stars = value / 10 ** decimals
    return stars / 100 if tag1 == STARRED and not revoked and 0 <= stars <= 100 else None


def rate(c, now, call=reputation):
    """(agents read, feedbacks, ratings, clients unread): each verified agent's whole feedback
    (feedback) kept whole (gathered, once while unchanged) and a row each in rated, its rating
    (rating). An agent whose chain was not read, or refused even its clients, keeps the rows it
    had till the next pass; one no longer verified has its rows go. Each agent is committed as
    it is done."""
    c.execute("delete from rated where (chain, agent) not in (select chain, agent from agents)")
    done = [0, 0, 0, 0]
    for chain_id, agent in c.execute("select distinct chain, agent from agents"
                                     " order by chain, agent").fetchall():
        try:
            said, unread = feedback(chain_id, agent, call)
        except (OSError, RuntimeError):  # not read, or its clients refused too
            continue
        source = f"eip155:{chain_id}:{REPUTATION}"
        seq = kept(c, source, f"{source}:readAllFeedback({agent})",
                   json.dumps({**said, "unread": unread}).encode(), now)
        rows = [(chain_id, agent, client.lower(), n, value / 10 ** decimals, tag1, tag2,
                 int(revoked), rating(value, decimals, tag1, revoked), seq)
                for client, n, value, decimals, tag1, tag2, revoked in zip(*map(said.get, NAMES))]
        c.execute("delete from rated where chain = ? and agent = ?", (chain_id, agent))
        c.executemany("insert or replace into rated (chain, agent, client, n, value, tag1, tag2,"
                      " revoked, rating, page) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
        c.commit()
        done = [done[0] + 1, done[1] + len(rows),
                done[2] + sum(r[8] is not None for r in rows), done[3] + len(unread)]
    c.commit()
    return tuple(done)


def hosts(c):
    """Each host an active listing's https id is on, lowercase, as nostr.external writes it."""
    out = set()
    for (at,) in c.execute("select distinct l.id from listed l join listings s using (source,"
                           " name) where l.id >= 'https://' and l.id < 'https:/0' and s.status ="
                           " 'active'"):
        if host := urlsplit(at).hostname:
            out.add(host)
    return out


def due(c, now):
    """The hosts to ask: each listed host never asked, then each asked AGAIN ago or more."""
    asked = dict(c.execute("select host, checked from registered"))
    return sorted((h for h in hosts(c) if asked.get(h, now - AGAIN) <= now - AGAIN),
                  key=lambda h: (h in asked, asked.get(h, 0), h))


def registrations(said):
    """(chain id, agentId) of each registration a registration file names in the canonical
    Identity Registry on a chain read (RPC), each once, in order: its agentRegistry
    eip155:<chain id>:<IDENTITY>, its agentId a whole number."""
    out = []
    for r in said.get("registrations") or [] if isinstance(said, dict) else []:
        if not isinstance(r, dict) or not isinstance(r.get("agentRegistry"), str):
            continue
        space, _, rest = r["agentRegistry"].partition(":")
        chain_id, _, registry = rest.partition(":")
        agent = r.get("agentId")
        if isinstance(agent, str) and agent.isascii() and agent.isdigit():
            agent = int(agent)
        if (space == "eip155" and chain_id.isascii() and chain_id.isdigit()
                and int(chain_id) in RPC and registry.lower() == IDENTITY
                and isinstance(agent, int) and not isinstance(agent, bool) and 0 <= agent < 2**63
                and (int(chain_id), agent) not in out):
            out.append((int(chain_id), agent))
    return out


def card(uri, ask=ask):
    """The registration file an agentURI names, as read: a data: URI's own (the ERC's whole file
    on chain), an https URL's answer as a host is asked (ask), an ipfs:// one's by the first of
    GATEWAYS to answer; None for any other or none."""
    if not isinstance(uri, str):
        return None
    if uri.startswith("ipfs://"):
        path = "/ipfs/" + uri[len("ipfs://"):].removeprefix("ipfs/")
        return next((b for g in GATEWAYS if (b := ask(g, path)) is not None), None)
    if uri.startswith("data:"):
        head, _, data = uri.partition(",")
        try:
            body = base64.b64decode(data, validate=True) if head.endswith(";base64") else \
                unquote(data).encode()
        except (binascii.Error, ValueError):
            return None
        return body if len(body) <= MOST else None
    try:
        at = urlsplit(uri)
        port = at.port or nip05.PORT
    except ValueError:
        return None
    if at.scheme.lower() != "https" or not at.hostname:
        return None
    return ask(at.hostname, (at.path or "/") + (f"?{at.query}" if at.query else ""), port=port)


def endpoints(body, host):
    """The NIP-73 ids of the endpoints a registration file's services name on host, each once,
    no / at their end."""
    try:
        said = json.loads(body)
    except (ValueError, RecursionError):
        return []
    services = said.get("services") or said.get("endpoints") if isinstance(said, dict) else None
    out = []
    for s in services if isinstance(services, list) else ():
        endpoint = s.get("endpoint") if isinstance(s, dict) else None
        try:
            at = nostr.external(endpoint) if isinstance(endpoint, str) else None
        except ValueError:
            continue
        if at and at[0].startswith("https://") and urlsplit(at[0]).hostname == host \
                and (named := at[0].rstrip("/")) not in out:
            out.append(named)
    return out


def under(c, endpoints):
    """The listed ids each an endpoint or a resource under its path, each once, in order: an
    agent naming its host's root names all it serves there (RFC 3986's hierarchy)."""
    out = []
    for e in endpoints:
        for (at,) in c.execute("select distinct id from listed where id = ? or id >= ? and id < ?"
                               " order by id", (e, e + "/", e + "0")):
            if at not in out:
                out.append(at)
    return out


def kept(c, source, url, body, now):
    """The seq of an answer kept whole (gathered): the one kept last where it is the same."""
    text = body.decode(errors="replace")
    row = c.execute("select seq, body from gathered where url = ? order by seq desc limit 1",
                    (url,)).fetchone()
    if row and row["body"] == text:
        return row["seq"]
    return c.execute("insert into gathered (source, url, at, body) values (?, ?, ?, ?)",
                     (source, url, now, text)).lastrowid


def verify(c, now, ask=ask, token_uri=token_uri, workers=WORKERS):
    """(hosts asked, agents verified): each listed host due (due) asked for its registration, a
    pool of workers at once, then each canonical agent it names read on its chain and its file
    read, one at a time, and kept as its host's where its own file names a listed endpoint there,
    or one a listed resource is under (agents). A JSON object answered is kept whole; a host
    whose agent's chain or file could not be read is asked again the next pass. Each host is
    committed as it is done, so a pass cut short goes on from there."""
    hosts_due, done = due(c, now), [0, 0]  # asked workers * 8 at a time, so the answers held
    # wait on the chain's reads no longer than the next few hosts take

    def asked(host):
        return host, ask(host, WELL_KNOWN)

    with ThreadPoolExecutor(workers) as pool:
        for host, body in (a for at in range(0, len(hosts_due), workers * 8)
                           for a in pool.map(asked, hosts_due[at:at + workers * 8])):
            try:
                said = json.loads(body) if body is not None else None
            except (ValueError, RecursionError):
                said = None
            if not isinstance(said, dict):
                said = None
            try:
                found = [(chain_id, agent, uri) for chain_id, agent in registrations(said)
                         if (uri := token_uri(chain_id, agent))]
                files = [(chain_id, agent, uri, card(uri, ask)) for chain_id, agent, uri in found]
            except OSError:  # its chain not read: the host is asked again the next pass
                continue
            if any(f is None and uri.startswith(("https://", "ipfs://")) for *_, uri, f in files):
                continue  # a file not read, which may answer the next pass
            page = None if said is None else kept(c, host, f"https://{host}{WELL_KNOWN}", body,
                                                  now)
            c.execute("delete from agents where host = ?", (host,))
            for chain_id, agent, uri, file in files:
                if file is not None and (things := under(c, endpoints(file, host))):
                    seq = kept(c, f"eip155:{chain_id}:{IDENTITY}", uri, file, now)
                    c.executemany("insert or ignore into agents (id, chain, agent, host, card)"
                                  " values (?, ?, ?, ?, ?)",
                                  [(t, chain_id, agent, host, seq) for t in things])
                    done[1] += 1
            c.execute("insert or replace into registered (host, checked, page) values (?, ?, ?)",
                      (host, now, page))
            c.commit()
            done[0] += 1
    return tuple(done)

