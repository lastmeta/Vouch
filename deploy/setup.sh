#!/usr/bin/env bash
# Once, on a fresh Ubuntu 24.04 box, as root (RUNBOOK.md, "A new box"): Docker, 2 GB of swap, the
# firewall (ssh, 80, 443), the restart an update calls for at 08:00 UTC, the network front and
# /root/sites every app's site joins the front by (RUNBOOK.md, "The front"), Vouch's data folder,
# /root/vouch/.env with its domain, Vouch's key
# and the weight key, and .env.pds with Bluesky's PDS's secrets. The keys come first on stdin, the dev box key file's lines, which bash runs
# as the assignments they are, so neither is ever in argv, git or a log; Vouch's signs the seeded
# topics, so the server's are the dev box's (keys.UNMADE: neither is made where
# it signs). Run again, it changes only what is missing. From the repository root:
#
#     { grep -E '^VOUCH_KEY_(VOUCH|WEIGHT)=' ~/.config/agent-keys/keys.env; cat deploy/setup.sh; } | deploy/box.sh "bash -s <domain>"
set -euo pipefail
domain=${1:?usage: setup.sh <domain>}
command -v docker >/dev/null || curl -fsSL https://get.docker.com | sh
if [ ! -e /swapfile ]; then
  fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap -q /swapfile && swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi
ufw allow OpenSSH >/dev/null && ufw allow 80/tcp >/dev/null && ufw allow 443 >/dev/null
ufw --force enable >/dev/null
# Ubuntu installs security updates each day (unattended-upgrades) and restarts for none unless told:
# where one calls for it, the box restarts at 08:00 UTC, a quiet hour after the day's install (06:00
# to 07:00), and every container comes back by its restart policy (RUNBOOK.md, "The front")
printf 'Unattended-Upgrade::Automatic-Reboot "true";\nUnattended-Upgrade::Automatic-Reboot-Time "08:00";\n' \
  > /etc/apt/apt.conf.d/52reboot
docker network inspect front >/dev/null 2>&1 \
  || docker network create --subnet 172.16.80.0/24 --ip-range 172.16.80.128/25 front >/dev/null
mkdir -p /root/vouch /root/sites
install -d -o 1000 -g 1000 /shared/vouch
[ -e /root/vouch/.env ] || (umask 077; cat > /root/vouch/.env <<ENV
# /root/vouch/.env (RUNBOOK.md): ship.sh sets TAG; the rest is set here once
TAG=
VOUCH_DOMAIN=$domain
ENV
)
for key in VOUCH_KEY_VOUCH VOUCH_KEY_WEIGHT; do
  grep -q "^$key=" /root/vouch/.env && continue
  [[ ${!key:-} =~ ^0x[0-9a-f]{64}$ ]] || { echo "!! no $key before the script on stdin (its header)" >&2; exit 1; }
  echo "$key=${!key}" >> /root/vouch/.env
done
# Bluesky's PDS's secrets (compose.yml's pds), as its installer makes them
[ -e /root/vouch/.env.pds ] || (umask 077; cat > /root/vouch/.env.pds <<ENV
# /root/vouch/.env.pds: Bluesky's PDS's secrets (compose.yml's pds), set here once; a move takes this file
PDS_JWT_SECRET=$(openssl rand -hex 16)
PDS_ADMIN_PASSWORD=$(openssl rand -hex 16)
PDS_PLC_ROTATION_KEY_K256_PRIVATE_KEY_HEX=$(openssl ecparam -name secp256k1 -genkey -noout -outform DER | tail -c +8 | head -c 32 | od -An -tx1 | tr -d ' \n')
ENV
)
echo "set up: $(docker --version), swap $(swapon --show=SIZE --noheadings), ufw $(ufw status | head -1)"
