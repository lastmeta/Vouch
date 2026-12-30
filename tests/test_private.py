"""What Vouch never keeps (OVERVIEW.md, "What the relay takes"): a secret key, a person's email
address. Each key here is made as the test runs, so no scanner reads one in the source."""
import pytest

from vouch import nostr, private

BODY = "a1B2c3D4" * 8  # letters and digits, as a random key's


@pytest.mark.parametrize("key", [
    "sk-ant-api03-" + BODY, "sk-proj-" + BODY, "sk-" + BODY[:48], "sk_live_" + BODY[:24],
    "whsec_" + BODY[:32], "ghp_" + BODY[:36], "github_pat_" + BODY[:50], "glpat-" + BODY[:20],
    "AKIA" + "Q7" * 8, "AIza" + BODY[:35], "xoxb-" + BODY[:40], "hf_" + BODY[:34],
    "npm_" + BODY[:36], "SG." + BODY[:22] + "." + BODY[:43], "tvly-" + BODY[:32],
    "re_" + BODY[:8] + "_" + BODY[:24], "sb_secret_" + BODY[:30],
    "123456789:AA" + BODY[:33], nostr.nsec("ab" * 32),
    ".".join(["eyJ" + BODY[:20], "eyJ" + BODY[:20], BODY[:43]]),
    "-----BEGIN RSA PRIVATE KEY-----\n" + BODY])
def test_a_secret_key_is_found_and_its_start_alone_is_said(key):
    said = private.held(f"I called it with {key} and it answered in 2 s.")
    assert "what reads as a secret key" in said and key[8:] not in said


@pytest.mark.parametrize("address", [
    "jane@acme.io", "Jane.Doe+tax@gmail.com", "j_doe@mail.acme.co.uk", "JANE@ACME.COM"])
def test_a_persons_address_is_found_and_not_quoted(address):
    said = private.held(f"It mailed {address} at once.")
    assert "what reads as a person's email address" in said and address not in said


@pytest.mark.parametrize("text", [
    "set ANTHROPIC_API_KEY=sk-ant-your-key-here-before-you-start",  # no digit: a placeholder
    "AWS's sample AKIAIOSFODNN7EXAMPLE and sk-... are not keys",
    "the tx 0x" + "ab" * 32 + " and the id " + "1f" * 32,  # bare hex: ids, hashes
    "the volume disk-" + "0f1e" * 10,  # sk- inside a word
    "git@github.com:org/repo.git, ssh root@my-box.dev, support@vouch.io, noreply@acme.com",
    "you@example.com, a@b.test, delivered@resend.dev, _@vouchindex.dev",
    "pkg:npm/left-pad@1.3.0, lodash@latest, react@19.0.0-rc.beta, icon@2x.png, @scope/name",
    "postgres://postgres:[YOUR-PASSWORD]@db.abc.supabase.co:5432/postgres",
    "eyJ is how a JWT starts; -----BEGIN PRIVATE KEY----- is a PEM's header"])
def test_what_only_looks_like_one_is_kept(text):
    assert private.held(text) is None


def test_an_events_tags_are_asked_but_an_images_blurhash_and_a_profiles_addresses():
    def event(kind, content="", tags=()):
        return {"kind": kind, "content": content, "tags": [list(t) for t in tags]}
    assert private.problem(event(1, "hi", [["t", "vouch"], ["subject", "jane@acme.io"]]))
    assert not private.problem(event(1, "a picture", [["imeta", "blurhash #bP@e.sSsTn jane@acme.io"]]))
    profile = '{"nip05": "jane@acme.io", "lud16": "jane@wallet.io"}'
    assert not private.problem(event(0, profile))
    assert private.problem(event(0, profile + " sk_live_" + BODY[:24]))
