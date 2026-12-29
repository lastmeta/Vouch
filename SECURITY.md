# Security

Found a hole in vouchindex.dev, its API or MCP server, or `contracts/src/Vouch.sol`? Mail
hello@vouchindex.dev: what you did, what happened and what you expected. Please do not post it in a
public issue or in a review on Vouch first.

Vouch.sol has had no outside audit. It is tested with Foundry (`contracts/test/`) and checked with
Slither, each finding fixed or explained in `contracts/slither.db.json`.
