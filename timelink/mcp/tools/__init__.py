"""Tool modules of the Timelink MCP server, one per group (§3)."""

from timelink.mcp.tools import (
    attributes,
    discovery,
    guide,
    identity,
    participation,
    provenance,
    relations,
    sources,
)

ALL_MODULES = (discovery, attributes, relations, sources, guide, identity, participation, provenance)

__all__ = [
    "ALL_MODULES",
    "attributes",
    "discovery",
    "guide",
    "identity",
    "participation",
    "provenance",
    "relations",
    "sources",
]
