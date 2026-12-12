"""The guide tool: timelink_guide (§3.20)."""

from __future__ import annotations

from timelink.mcp.errors import tool_errors as _wrapped
from timelink.mcp.guide import TOPICS, load_topic, topic_names


def timelink_guide(topic: str = "overview") -> str:
    """One topic of the agent guide, as markdown.

    The guide is the reference an agent should read before designing a
    search: how Timelink represents its data, how identity works, and the
    canonical query playbooks. With no topic it returns the overview,
    the same text the server sends as instructions.

    Args:
        topic: ``overview``, ``structure``, ``linking`` or ``strategies``
            (``schema`` is accepted for ``structure``).

    Returns:
        The topic text.

    Raises:
        ValueError: for an unknown topic; the message lists the topics.
    """
    try:
        return load_topic(topic)
    except KeyError as exc:
        raise ValueError(str(exc.args[0])) from None


def register(mcp) -> None:
    """Attach this module's tools to the FastMCP server."""
    mcp.tool(
        name="timelink_guide",
        description=(
            "The agent guide, as markdown: read it before designing a search. Topics: "
            + "; ".join(f"{name} — {spec.summary}" for name, spec in TOPICS.items())
            + f" Default topic: overview. Topics are also resources at timelink://guide/<topic> "
            f"({len(topic_names())} topics)."
        ),
    )(_wrapped(timelink_guide))
