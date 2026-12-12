# Timelink database structure — reference for agents

The reference lives in the package, as the single copy the MCP server
ships and serves:

- `timelink/mcp/data/db-structure.md` — this document: the conceptual
  model, tables, views, conventions and recipes
- `timelink/mcp/data/linking.md` — occurrences, real entities, identity
- `timelink/mcp/data/strategies.md` — the canonical query playbooks
- `timelink/mcp/data/overview.md` — what the server sends as instructions

Agents receive them through the `timelink_guide` tool and the
`timelink://guide/<topic>` resources (the `structure` topic also as
`timelink://schema/{database}`). Edit them there. This file used to be a
draft copy of the structure reference and drifted behind the packaged
one.
