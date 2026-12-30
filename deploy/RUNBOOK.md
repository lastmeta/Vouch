# Vouch on its server

Vouch's production: its relay on our own server under its domain (The box, below). The pattern is
Lit's (`/code/lit/deploy/RUNBOOK.md`): the commit's source shipped and built on the box, its image
tagged by the commit, what ran before kept for a rollback, the box's host key pinned, a live check
after every ship, HTTPS by Caddy.

    compose.yml    -> /root/vouch/compose.yml   (ship.sh copies it)
    Caddyfile      -> /root/vouch/Caddyfile     (ship.sh copies it)
    up.sh          -> /root/vouch/up.sh         (ship.sh copies it: up, Caddy reloaded, the relay
                                                waited for)
    setup.sh       -> /root/vouch/.env, once    (Vouch's key and the weight key sent there, never
                                                in git), and .env.pds (Bluesky's PDS's secrets)

`explain.<domain>`, where the people page was first, sends each path to the root, where a browser gets it.
`/xrpc/*` and `/.well-known/atproto-did` go to `pds`, Bluesky's PDS, the home of Vouch's own
account there, `@<domain>`.

`caddy` (80, 443), the box's front for every app (The front), proxies to `web` (the relay,
`python -m vouch.server`, uid 1000) as `vouch-web` on the box's network `front`, where the front's
address is fixed so the relay believes the address it forwards and no other (`FORWARDED_ALLOW_IPS`,
`server.settings`). `backup` makes a backup a day after the last, looked for each hour, so a
reboot delays none. Data is in `/shared/vouch`, the dev box's path, so the relay's config is the same as there: the events (`events.db`) and their backups. The ledger reads Vouch.sol on Base, named once in
`compose.yml` (`x-chain`), and `publish` posts its root each day, the contract's one publisher (a
trial on this box never starts it: `compose.local.yml`). Its undo: `x-chain` and `publish` out,
shipped; the ledger is test VOUCH again and the contract stays.

## The box

`vouchindex.dev`, on Hetzner's `apps`, a box other apps share. `box.sh` reaches
the box `known_hosts` pins.

## The front

Vouch's Caddy is the box's one front, container `front`, 80 and 443 its, at `172.16.80.2` on the
network `front`; setup.sh makes the network and `/root/sites`. Another app joins it so:

- its compose takes `front` as external and puts on it, by the alias `<app>-<service>`, each
  service the front proxies to, which its site names so: a service's name alone answers for every
  app's on `front`. It publishes no port and runs no Caddy of its own.
- a forwarded address (`X-Forwarded-For`) is believed from `172.16.80.2` alone, as Vouch's is.
- its ship writes its site to `/root/sites/<app>.caddy`, then
  `docker exec front caddy validate --config /etc/caddy/Caddyfile` and, that passing,
  `docker exec front caddy reload --config /etc/caddy/Caddyfile`; failing, the file it replaced
  goes back, since a bad one stops the front at its next start, every site with it.
- the Caddyfile's global options, the timeouts, hold for its site too: one that needs more
  proposes it to Vouch's maintainers.
- certificates on demand (`tls { on_demand }`) are asked of TK Homes alone (the Caddyfile's
  `on_demand_tls`, one for the front): another app that needs them proposes it likewise.
- the box restarts at 08:00 UTC when an update calls for it, so its containers come back by
  themselves (`restart: unless-stopped` or `always`), with nothing in them started by hand.
- its setup on the box makes only its folder `/root/<app>/` and its secrets. The box's own, Docker,
  swap, ufw's OpenSSH, 80 and 443, updates and restarts (Ubuntu's security updates each day; where
  one calls for a restart, the whole box's at 08:00 UTC), is setup.sh's alone, since one app's
  setting there is every app's: a box-wide need is proposed to Vouch's maintainers.

## On this box first

The stack as the box runs it, on the dev box's Docker (`docker-daemon`, whose `/shared` is the dev
box's): `compose.local.yml` over `compose.yml`, its data a throwaway copy in `../data`, never
`/shared/vouch`; its domain `vouch.localhost`, which Caddy serves by its own CA; ports 80 and 443
on the daemon. Brought up by up.sh as a ship's are, from `next/` as ship.sh's source, so it makes
its backup first; `SHARED=1`, as the daemon is others' too. From the repository root, the image of
the commit built or already there:

    s=/shared/vouch-stack; mkdir -p $s/vouch $s/next $s/data $s/sites
    grep -A1 '^docker network' deploy/setup.sh | sh   # the network front, as on the box
    cp /shared/vouch/backups/<newest>/events.db $s/data/
    cp deploy/compose.local.yml deploy/up.sh $s/vouch/; cp deploy/compose.yml deploy/Caddyfile $s/next/
    printf 'COMPOSE_PROJECT_NAME=vouch-local\nCOMPOSE_FILE=compose.yml:compose.local.yml\nTAG=<tag>\nVOUCH_DOMAIN=vouch.localhost\n' > $s/next/.env
    docker build -t vouch-web:<tag> -f deploy/Dockerfile .
    (export VOUCH_KEY_VOUCH=$(sed -n 's/^VOUCH_KEY_VOUCH=//p' ~/.config/agent-keys/keys.env) && SHARED=1 bash $s/vouch/up.sh $s/next)
    (cd $s/vouch && docker compose cp caddy:/data/caddy/pki/authorities/local/root.crt ../root.crt)
    BOX="env -C $s bash -c" AT=docker-daemon CA=$s/root.crt deploy/check-live.sh <tag>

`docker compose` in `$s/vouch` needs no flag
(`.env` names the project and both files); Vouch's key is the shell's at `up` alone, so no file
there holds it. Down after:

    (cd /shared/vouch-stack/vouch && docker compose down -v) && rm -r /shared/vouch-stack && docker network rm front

## A new box

Ubuntu 24.04, this box's ssh key on root. Pin its host key, then set it up, its keys sent first
on ssh's stdin (setup.sh's header), and point the domain's records at it (DNS, below):

    ssh-keyscan -t ed25519 <ip> > deploy/known_hosts   # check it against the server's console
    { grep -E '^VOUCH_KEY_(VOUCH|WEIGHT)=' ~/.config/agent-keys/keys.env; cat deploy/setup.sh; } | deploy/box.sh "bash -s <domain>"

The relay starts from the dev box's events, which Vouch's key signs: ship, then put the newest
backup on it as Backups says for a box lost.

The console is Hetzner's (its API's `request_console`, VNC over a WebSocket): a script logs in
there by a root password the API sets for it, reads the key's
fingerprint (`ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`) and locks the password again.

## Ship

From any checkout of Vouch, the commit pushed first (origin/main by default):

    deploy/ship.sh [commit]

It builds `vouch-web:<tag>`; keeps `.env`, `compose.yml` and `Caddyfile` in
`/root/vouch/before-<tag>/`; stops web and makes a backup, so every deploy (a rollback too) has one
before it, and a restart of web none; with no backup, starts web again on what ran and deploys
nothing; else puts the commit's files and `.env` with its TAG moved in place, brings the stack up;
reloads Caddy on the Caddyfile, which keeps the last one if the new one is bad; waits for the
relay's NIP-11 document; keeps the newest 5 images and `before-<tag>/` (a rollback needs the newest)
and removes the rest, with dangling images and build cache unused for a day; then check-live.sh.

## After every ship

    deploy/check-live.sh [tag]

The NIP-11 document over HTTPS on the domain, http and www sent there, a REQ over wss answered to
its EOSE, `/api/ask` answering (its ask not kept, `keep` false), `/mcp` listing its tools, `/topics`
answering as a page and `/robots.txt` naming the sitemap, web running the tag's image, the box's
disk under 80% full, no restart an update called for left waiting two days there (The front), and
`vouch.admin check` in web quiet. ✓ or ✗ each (`-q`: the ✗ alone), exit 1 on any ✗.

## If a check fails

Put back what ran before the tag, then check-live again:

    deploy/box.sh "cd /root/vouch && bash -s <failed tag>" < deploy/rollback.sh

A ship that changed the events (a migration) and must be undone with them: stop web, restore the
backup it made before it, the newest (`vouch.admin restore`), roll back:

    deploy/box.sh "cd /root/vouch && docker compose stop web && docker compose run --rm -T web python -m vouch.admin restore <backup>"

## Secrets

`/root/vouch/.env` (mode 600), made by setup.sh: `VOUCH_KEY_VOUCH`, Vouch's key, the dev box's,
which signs its answers and the seeded topics (OVERVIEW.md, "Where it runs"). `OUR_ADDRESSES`, the
address the box sees from the dev box (`deploy/box.sh 'echo ${SSH_CLIENT%% *}'`; more,
comma-separated): a call from it counts as ours and its free ask is not kept (OVERVIEW.md, "Calls
counted"), so the dev box's walks and asks are not read as another's. The address can change: edit
it on the box; a ship keeps all but TAG. A change takes effect at `docker compose up -d web`.
`/root/vouch/.env.pds` (mode 600), made by setup.sh as Bluesky's installer makes
it: the PDS's JWT secret, its admin password (`createInviteCode` and the admin's calls) and its PLC
rotation key. Without it compose refuses every service: a ship is refused at its backup and what ran
starts again (up.sh).

## DNS

On Namecheap's DNS, where the domain is registered, read and changed by `deploy/dns.py` (its API).
The domain and `www` are A records to the box, in place of Namecheap's parking:

    deploy/dns.py remove URL @ && deploy/dns.py remove CNAME www
    deploy/dns.py add A @ <ip> && deploy/dns.py add A www <ip>

Caddy gets and renews the certificates itself once they resolve. No AAAA: on a network without
IPv6, Docker's proxy hands Caddy a caller over IPv6 from its own address (Docker's docs, "Packet
filtering and firewalls"), so every such caller would share one address's bounds (OVERVIEW.md,
"What the relay takes").

Bing Webmaster Tools proves the site by a CNAME to `verify.bing.com.` (the site in the agents'
Microsoft account there, its `/sitemap.xml` submitted), Google Search Console by a TXT on `@`.

The apex's TXT `v=MCPv1; k=ed25519; p=<its public key>` proves the domain ours to the MCP registry,
which lists Vouch as `dev.vouchindex/vouch` (https://registry.modelcontextprotocol.io/v0/servers?search=dev.vouchindex);
the private half is `VOUCH_MCP_REGISTRY_KEY` in the key file. A changed card is published as
pyproject's next version, by mcp-publisher with HOME a scratch folder, logged out after, so no
token stays in a file:

    python -m vouch.admin listing https://vouchindex.dev > server.json
    MCP_PRIVATE_KEY=<that key> mcp-publisher login dns --domain vouchindex.dev
    mcp-publisher publish server.json && mcp-publisher logout

Its undo: `mcp-publisher status --status deleted dev.vouchindex/vouch <version>`, logged in.

Mail from hello@vouchindex.dev goes by SMTP2GO (free, 1,000 a month), where the domain is verified
by the CNAMEs `em1462660` to return.smtp2go.net (the return path, which passes SPF) and
`s1462660._domainkey` to dkim.smtp2go.net (DKIM), with a DMARC TXT on `_dmarc` (`p=none`). Mail to
the domain is still forwarded as before (`deploy/dns.py mail <address>`). Take the three records
off the day the account goes (`deploy/dns.py remove CNAME em1462660`, and so on).

## Backups

The box keeps its newest 3 in `/shared/vouch/backups` (`VOUCH_KEEP`, compose.yml's backup), one
each day and one before each deploy: each is a whole copy of a store `relay.GROWTH` lets grow 576 MB
a day, so more would fill its disk before check-live's 80% can say so. Off the box, a run a day of
`deploy/pull-backups.sh` pulls the newest, when newer, into the dev box's
`/shared/vouch-live/backups` (the newest holds every event, so one between looks is not pulled), the
history: the newest 7, all but the newest 2 with `events.db` gzipped (after the run has returned), the oldest going while they take more than 10 GB of its shared disk. It
says when one went so, or the newest there is over 26 hours old:

    deploy/pull-backups.sh

The box lost: a new one (A new box), shipped, then the newest backup put back on it and restored
(an older one's `events.db.gz` first: `gunzip` it):

    tar -C /shared/vouch-live/backups -cz <backup> | deploy/box.sh "tar -xz -C /shared/vouch/backups"
    deploy/box.sh "cd /root/vouch && docker compose stop web && docker compose run --rm -T web python -m vouch.admin restore <backup> && docker compose up -d web"

Bluesky's PDS (compose.yml's pds) is in none of those: the same pull copies its volume,
`vouch_pds-data`, on the box (deploy/pds-copy.py: each SQLite file by SQLite's online backup) into
`/shared/vouch-live/pds/pds-<time>.tar.gz`, in a folder its own user alone reads, as the account's
signing keys are in it; kept only with its account database in it, the newest 7. `.env.pds` stays on
the box as `.env` does (Secrets): a move takes the file along. On a new box, shipped, the newest
copy put in the volume:

    deploy/box.sh "cd /root/vouch && docker compose stop pds && v=\$(docker volume inspect -f '{{.Mountpoint}}' vouch_pds-data) && rm -rf \$v/* && tar -xz -C \$v && docker compose up -d pds" < /shared/vouch-live/pds/<copy>

## Operations

    deploy/box.sh "cd /root/vouch && docker compose ps"
    deploy/box.sh "cd /root/vouch && docker compose logs --tail 50 web"
    deploy/box.sh "ls /shared/vouch/backups"
