"""The repo is a Claude Code plugin marketplace: two commands give an agent Vouch's MCP server and
the line that has it ask before it picks and review after it used."""
import json
from pathlib import Path

import vouch
from vouch import server, web

ROOT = Path(__file__).parents[1]
PLUGIN = ROOT / "plugins" / "vouch"


def load(path):
    return json.loads(path.read_text())


def test_the_marketplace_names_the_plugin_at_its_folder():
    market = load(ROOT / ".claude-plugin" / "marketplace.json")
    manifest = load(PLUGIN / ".claude-plugin" / "plugin.json")
    entry, = market["plugins"]
    assert (market["name"], entry["name"], manifest["name"]) == ("vouch",) * 3
    assert ROOT / entry["source"] == PLUGIN
    for said in (entry, manifest):
        assert said["description"] == server.DESCRIPTION
    assert market["owner"]["email"] == manifest["author"]["email"] == web.CONTACT


def test_the_plugin_connects_vouch_over_http():
    server = load(PLUGIN / ".mcp.json")["mcpServers"]["vouch"]
    assert server == {"type": "http", "url": vouch.PUBLIC + "/mcp"}


def test_the_skill_keeps_the_paste_prompts_rule():
    head, _, body = (PLUGIN / "skills" / "vouch" / "SKILL.md").read_text().removeprefix("---\n").partition("\n---\n")
    assert "name: vouch" in head and "description: " in head
    assert web.RULE in " ".join(body.split())


def test_the_readme_gives_both_commands():
    readme = (ROOT / "README.md").read_text()
    assert "claude plugin marketplace add lastmeta/Vouch" in readme
    assert "claude plugin install vouch@vouch" in readme
