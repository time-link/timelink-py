"""The agent guide: packaged reference topics, served three ways.

The topics are markdown files in ``timelink/mcp/data`` (shipped by the
``mcp/data/*`` package-data glob). They reach an agent through

* the server instructions — the ``overview`` topic, read at import time,
* the ``timelink_guide`` tool — any topic, on demand,
* one static resource per topic — ``timelink://guide/<topic>``.

The overview sits in the context of every session, so it carries only
the rules an agent needs before its first call; everything else is one
tool call away. See ``timelink/mcp/AGENTS.md`` for how the pieces fit.
"""

from __future__ import annotations

from dataclasses import dataclass
from importlib import resources

#: directory of the guide files inside the ``timelink.mcp`` package
DATA_DIR = "data"

#: the topic behind ``timelink://schema/{database}``, kept for compatibility
SCHEMA_TOPIC = "structure"


@dataclass(frozen=True)
class Topic:
    """One guide topic: its name, packaged file and one-line summary."""

    name: str
    file: str
    summary: str


#: name -> topic, in presentation order
TOPICS = {
    "overview": Topic(
        "overview",
        "overview.md",
        "Start here: what the data means, the three workflows, and the topic index.",
    ),
    "structure": Topic(
        "structure",
        "db-structure.md",
        "Tables and views, ids, dates and wildcards; the conceptual model and query recipes.",
    ),
    "linking": Topic(
        "linking",
        "linking.md",
        "Occurrences vs real entities: identity relations, links, statuses, users, pitfalls.",
    ),
    "strategies": Topic(
        "strategies",
        "strategies.md",
        "The canonical query playbooks, tool call by tool call, and what the Python "
        "package offers beyond the tools.",
    ),
}

#: accepted spellings that differ from the topic names
ALIASES = {"schema": SCHEMA_TOPIC}


def topic_names() -> tuple[str, ...]:
    """The topic names, in presentation order."""
    return tuple(TOPICS)


def resolve_topic(topic: str) -> str:
    """Canonical topic name for ``topic`` (aliases allowed).

    Raises:
        KeyError: if ``topic`` is neither a topic nor an alias.
    """
    name = (topic or "").strip().lower()
    name = ALIASES.get(name, name)
    if name not in TOPICS:
        raise KeyError(f"unknown guide topic {topic!r}; topics are: {', '.join(TOPICS)}")
    return name


def load_topic(topic: str) -> str:
    """The text of one guide topic, read from the packaged file.

    Raises:
        KeyError: for an unknown topic (see :func:`resolve_topic`).
    """
    spec = TOPICS[resolve_topic(topic)]
    return (resources.files("timelink.mcp") / DATA_DIR / spec.file).read_text(encoding="utf-8")


__all__ = ["ALIASES", "DATA_DIR", "SCHEMA_TOPIC", "TOPICS", "Topic", "load_topic", "resolve_topic", "topic_names"]
