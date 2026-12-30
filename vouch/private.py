"""What reads as a secret key or a person's email address: what Vouch keeps is public, signed
and kept for good, so none of it is taken (OVERVIEW.md, "What the relay takes"). Shapes that are
surely one, each a vendor's own prefix or a format's header: never bare hex, which ids and
transaction hashes are."""
import re

from vouch import nostr

PREFIXED = re.compile(  # a vendor's key by the prefix it issues it with, not a word's middle
    r"(?<![A-Za-z0-9_-])(?:"
    r"sk-(?:ant|proj|svcacct|admin|or)-[A-Za-z0-9_-]{20,}"  # Anthropic, OpenAI, OpenRouter
    r"|sk-[A-Za-z0-9]{32,}"  # OpenAI's older keys
    r"|(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}|whsec_[A-Za-z0-9]{32,}"  # Stripe
    r"|gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{40,}"  # GitHub
    r"|glpat-[A-Za-z0-9_-]{20,}"  # GitLab
    r"|(?:AKIA|ASIA)[0-9A-Z]{16}"  # an AWS access key's id
    r"|AIza[0-9A-Za-z_-]{35}"  # Google
    r"|xox[abposr]-[0-9A-Za-z-]{20,}"  # Slack
    r"|hf_[A-Za-z0-9]{34,}|npm_[A-Za-z0-9]{36,}|pypi-AgEI[A-Za-z0-9_-]{50,}"
    r"|SG\.[A-Za-z0-9_-]{22}\.[A-Za-z0-9_-]{43}"  # SendGrid
    r"|(?:gsk|xai|pplx)[_-][A-Za-z0-9]{40,}|r8_[A-Za-z0-9]{37,}|tvly-[A-Za-z0-9-]{20,}"
    r"|re_[A-Za-z0-9]{8}_[A-Za-z0-9]{24}"  # Resend
    r"|sb_secret_[A-Za-z0-9_-]{20,}|dop_v1_[0-9a-f]{64}"  # Supabase, DigitalOcean
    r"|[0-9]{8,10}:AA[A-Za-z0-9_-]{33}"  # a Telegram bot's token
    r")")
SECRET = re.compile(  # and a format's: Nostr's nsec1, a JSON Web Token, a PEM private key
    r"nsec1[02-9ac-hj-np-z]{58}"
    r"|eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{20,}"
    r"|PRIVATE KEY-----[\s\S]{0,200}?[A-Za-z0-9+/]{40}")
EMAIL = re.compile(r"(?<![A-Za-z0-9._%+-])([A-Za-z0-9._%+-]+)@"
                   r"((?:[A-Za-z0-9-]+\.)+(?:[a-z]{2,}|[A-Z]{2,}))(?![A-Za-z0-9-])")
# no person's: a mailbox of a role (RFC 2142's and the like), a system's account or a
# placeholder, a name under a domain for examples and tests (RFC 2606, 6761) or a mail service's
# test address, and what is no address at all
ROLES = frozenset("""_ abuse admin billing contact deploy do-not-reply donotreply ec2-user email
    feedback git hello help hostmaster info legal mail mailer-daemon marketing name news no-reply
    noc noreply notifications onboarding postgres postmaster press privacy root sales security
    support team ubuntu user username webmaster you""".split())
TEST = re.compile(r"(?:^|\.)(?:example(?:\.(?:com|net|org))?|test|invalid|localhost|local"
                  r"|resend\.dev|simulator\.amazonses\.com)$")
NOT_MAIL = re.compile(r"v?\d+\.\d|\dx\.|.*\.(?:png|jpe?g|gif|svg|webp)$")  # a version, a file


def held(text):
    """What in text reads as a secret or a person's address, as a refusal says it, its first
    characters alone quoted; None when nothing does."""
    found = SECRET.search(text) or next(  # a placeholder has no digit, AWS's says EXAMPLE
        (m for m in PREFIXED.finditer(text)
         if any(c.isdigit() for c in m[0]) and not m[0].endswith("EXAMPLE")), None)
    if found:
        return said("a secret key", found[0][:8], "a placeholder")
    for m in EMAIL.finditer(text):
        local, domain = m[1].lower().split("+")[0], m[2].lower()
        if local not in ROLES and not TEST.search(domain) and not NOT_MAIL.match(domain):
            return said("a person's email address", m[0][:2], "one at example.com")


def said(what, start, instead):
    return (f"Vouch keeps what is sent public for good, and this holds what reads as {what}"
            f" ({start}…): cut it, or write {instead}")


def problem(e):
    """held of what an event says, its content and tags, but an image's metadata (imeta, NIP-92),
    whose blurhash is any characters; a profile (kind 0) names its own addresses (NIP-05, a
    lightning address), so its are not asked."""
    text = "\n".join([e["content"],
                      *(x for t in e["tags"] if t[0] != "imeta" for x in t[1:])])
    if e["kind"] == 0:
        return held(EMAIL.sub("", text))
    return held(text)
