"""FastMCP server assembly: 25 tools in eight groups plus the guide resources."""

from __future__ import annotations

try:  # mcp 2.x renamed FastMCP to MCPServer; the used API is identical
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP

from timelink.mcp.context import get_context
from timelink.mcp.guide import SCHEMA_TOPIC, TOPICS, load_topic
from timelink.mcp.tools import ALL_MODULES

#: What every client receives at connect time: the overview topic of the
#: guide (``timelink/mcp/data/overview.md``), so the rules that matter
#: before the first call never depend on a resource being read.
INSTRUCTIONS = load_topic("overview")


def load_db_structure() -> str:
    """The packaged database-structure reference (the ``structure`` guide topic)."""
    return load_topic(SCHEMA_TOPIC)


def _topic_reader(topic: str):
    """A zero-argument function returning one topic: a static resource."""

    def read() -> str:
        return load_topic(topic)

    read.__name__ = f"read_{topic}_topic"
    read.__doc__ = TOPICS[topic].summary
    return read


def create_server() -> FastMCP:
    """Build the FastMCP application with all tools and resources registered."""
    get_context()  # validate configuration early (bad env vars fail fast)
    mcp = FastMCP("timelink", instructions=INSTRUCTIONS)
    for module in ALL_MODULES:
        module.register(mcp)

    # One static resource per guide topic, so a client that lists resources
    # shows the guide without a template to expand.
    for topic, spec in TOPICS.items():
        mcp.resource(
            f"timelink://guide/{topic}",
            name=f"timelink-guide-{topic}",
            description=spec.summary,
        )(_topic_reader(topic))

    @mcp.resource(
        "timelink://schema/{database}",
        name="timelink-database-structure",
        description=TOPICS[SCHEMA_TOPIC].summary,
    )
    def db_structure(database: str) -> str:  # pylint: disable=unused-argument
        return load_db_structure()

    return mcp


# Module-level instance: the entry point for `timelink-mcp` and
# `python -m timelink.mcp`.
mcp = create_server()
