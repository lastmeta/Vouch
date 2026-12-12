#!/usr/bin/env python3
"""Vouch's DNS on Namecheap (RUNBOOK.md, "DNS"), from this machine, whose address Namecheap lets in:
    deploy/dns.py                             every record
    deploy/dns.py add <type> <name> <address>
    deploy/dns.py remove <type> <name>
A record is its type and name, as @ holds the box's A and the MCP registry's TXT. setHosts replaces
every record at once, so each change reads them all, changes one and sends all back with the
domain's EmailType; NAMECHEAP_API_USER and NAMECHEAP_API_KEY from the agents' keys. Lit's
deploy/dns.py, ported."""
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
held = [h for h in hosts if [h["Type"], h["Name"]] == args[1:3]]
if args[:1] == ["add"] and len(args) == 4:
    if held:
        sys.exit(f"{args[1]} {args[2]} has a record already")
    hosts.append({"Type": args[1], "Name": args[2], "Address": args[3], "TTL": "300"})
elif args[:1] == ["remove"] and len(args) == 3:
    if not held:
        sys.exit(f"{args[1]} {args[2]} has no record")
    hosts = [h for h in hosts if h not in held]
elif args:
    sys.exit(__doc__)
if args:
    params = {"EmailType": got.get("EmailType")}
    for i, h in enumerate(hosts, 1):
        params |= {f"HostName{i}": h["Name"], f"RecordType{i}": h["Type"],
                   f"Address{i}": h["Address"], f"TTL{i}": h.get("TTL", "300")}
        if h["Type"] == "MX":
            params[f"MXPref{i}"] = h.get("MXPref", "10")
    call("setHosts", **params)
    hosts = [h.attrib for h in call("getHosts").iter(NS + "host")]
for h in hosts:
    print(h["Type"], h["Name"], h["Address"], *(h["MXPref"],) * (h["Type"] == "MX"))
