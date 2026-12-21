#!/usr/bin/env python3
"""Vouch's DNS on Namecheap (RUNBOOK.md, "DNS"), from this machine, whose address Namecheap lets in:
    deploy/dns.py                               every record, and where the domain's mail goes
    deploy/dns.py add <type> <name> <address>   a record more, refused when the same one is there
    deploy/dns.py remove <type> <name> [part]   the one record matching, refused when not one does
    deploy/dns.py mail <address>                every address on the domain forwarded there
@ holds the box's A, and a TXT each for the MCP registry and Google's Search Console. setHosts replaces
every record at once, so each change reads them all, changes one and sends all back with the
domain's EmailType: FWD is Namecheap's mail forwarding, whose MX and SPF it publishes itself, in no
record read here, so a write keeps them. NAMECHEAP_API_USER and NAMECHEAP_API_KEY from the agents' keys. Lit's
deploy/dns.py, ported; its mail from prevuai's (3298c34); add and remove from the dev box's bin/dns."""
import os
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

SLD, TLD = "vouchindex", "dev"
NS = "{http://api.namecheap.com/xml.response}"
keys = dict(line.strip().split("=", 1) for line in open(os.path.expanduser(
    "~/.config/agent-keys/keys.env")) if "=" in line and not line.startswith("#"))
user = keys["NAMECHEAP_API_USER"]
here = urllib.request.urlopen("https://api.ipify.org", timeout=20).read().decode().strip()


def call(command, **params):
    query = dict(ApiUser=user, ApiKey=keys["NAMECHEAP_API_KEY"], UserName=user, ClientIp=here,
                 SLD=SLD, TLD=TLD, Command=f"namecheap.domains.dns.{command}", **params)
    root = ET.fromstring(urllib.request.urlopen("https://api.namecheap.com/xml.response",
                                                urllib.parse.urlencode(query).encode(), 60).read())
    if root.get("Status") != "OK":
        sys.exit(f"{command}: " + "; ".join(e.text or "" for e in root.iter(NS + "Error")))
    return root


got = call("getHosts").find(f".//{NS}DomainDNSGetHostsResult")
hosts = [h.attrib for h in got.findall(NS + "host")]
args = sys.argv[1:]
email = got.get("EmailType")
if args[:1] == ["add"] and len(args) == 4:
    if any([h["Type"], h["Name"], h["Address"]] == args[1:4] for h in hosts):
        sys.exit(f"{' '.join(args[1:4])} is there already")
    hosts.append({"Type": args[1], "Name": args[2], "Address": args[3], "TTL": "300"})
elif args[:1] == ["remove"] and len(args) in (3, 4):
    gone = [h for h in hosts if [h["Type"], h["Name"]] == args[1:3]
            and (len(args) == 3 or args[3] in h["Address"])]
    if len(gone) != 1:
        sys.exit(f"{len(gone)} records match, not one")
    hosts.remove(gone[0])
elif args[:1] == ["mail"] and len(args) == 2:
    hosts, email = [h for h in hosts if h["Type"] != "MX"], "FWD"
elif args:
    sys.exit(__doc__)
if args:
    params = {"EmailType": email}
    for i, h in enumerate(hosts, 1):
        params |= {f"HostName{i}": h["Name"], f"RecordType{i}": h["Type"],
                   f"Address{i}": h["Address"], f"TTL{i}": h.get("TTL", "300")}
        if h["Type"] == "MX":
            params[f"MXPref{i}"] = h.get("MXPref", "10")
    call("setHosts", **params)
    if args[0] == "mail":
        call("setEmailForwarding", DomainName=f"{SLD}.{TLD}", MailBox1="*", ForwardTo1=args[1])
    hosts = [h.attrib for h in call("getHosts").iter(NS + "host")]
for h in hosts:
    print(h["Type"], h["Name"], h["Address"], *(h["MXPref"],) * (h["Type"] == "MX"))
for f in call("getEmailForwarding", DomainName=f"{SLD}.{TLD}").iter(NS + "Forward"):
    print("mail", f.get("mailbox"), f.text)
