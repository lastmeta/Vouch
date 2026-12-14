import os

PUBLIC = "https://vouchindex.dev"  # Vouch's own server (deploy/RUNBOOK.md)


def port():
    """Vouch's port on this box, VOUCH_PORT when set: where it serves and where it is called."""
    return int(os.environ.get("VOUCH_PORT") or 8790)
