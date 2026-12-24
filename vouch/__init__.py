import os
from urllib.parse import urlsplit

PUBLIC = "https://vouchindex.dev"  # Vouch's own server (deploy/RUNBOOK.md)
SOURCE = "https://github.com/lastmeta/Vouch"  # its code, public
# what Vouch passes a verdict on, as the home page and the agents' text say it, the words an
# asker types first ("API", "MCP server")
EACH = "each API, MCP server, product, service, protocol and technology"


def port():
    """Vouch's port on this box, VOUCH_PORT when set: where it serves and where it is called."""
    return int(os.environ.get("VOUCH_PORT") or 8790)


def relay_url(base):
    """The relay at base, Vouch's server or this box's: wss where base is https."""
    at = urlsplit(base)
    return f"{'wss' if at.scheme == 'https' else 'ws'}://{at.netloc}/"
