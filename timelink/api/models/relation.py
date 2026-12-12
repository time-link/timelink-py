import warnings

# pylint: disable=import-error
from sqlalchemy import Column, String, ForeignKey, Index
from sqlalchemy.orm import relationship

from timelink.kleio.utilities import (
    kleio_escape,
    quote_long_text,
    format_timelink_date as ftld,
)
from .entity import Entity


class Relation(Entity):
    """represents a relation between two entities.

    Relations have a type, a value, a date and an optional observation.

    Args:
        id (str): the id of the relation
        origin (str): the id of the origin entity
        destination (str): the id of the destination entity
        the_type (str): the type of the relation
        the_value (str): the value of the relation
        the_date (str): the date of the relation
        obs (str): an observation about the relation

    Also, for the entity super class:
        groupname (str): the name of the group
        inside (str): the id of the containing entity
        the_line (str): the line of the entity in the source
        the_level (str): the level of the entity in the source
        the_order (str): the order of the entity in the source

    """

    __tablename__ = "relations"

    id = Column(String, ForeignKey("entities.id", ondelete="CASCADE"), primary_key=True)
    # rel_entity = relationship("Entity",
    #                   foreign_keys='id',back_populates='rel')
    origin = Column(String, ForeignKey("entities.id"), index=True)
    org = relationship(Entity, foreign_keys=[origin], back_populates="rels_out")

    destination = Column(String, ForeignKey("entities.id"), index=True)
    dest = relationship("Entity", foreign_keys=[destination], back_populates="rels_in")
    the_type = Column(String, index=True)
    the_value = Column(String, index=True)
    the_date = Column(String, index=True)
    obs = Column(String)

    __mapper_args__ = {
        "polymorphic_identity": "relation",
        "inherit_condition": id == Entity.id,
    }

    __table_args__ = (Index("relations_type_value", "the_type", "the_value"),)

    # key of extra_info["destination"] with the destination of a relation
    # that waits for an occurrence not in the database yet
    PENDING_DESTINATION = "pending_destination"

    @property
    def dest_class(self):
        if self.dest is None:
            if self.pending_destination is None:
                relinfo = repr(self)
                warnings.warn(f"Missing destination for relation\n {relinfo}", UserWarning, stacklevel=2)
            return None
        return self.dest.pom_class

    @property
    def pending_destination(self):
        """The destination of a relation waiting for an occurrence not in the database yet

        A same_as whose destination was not in the database when its source
        was imported is stored with an empty ``destination`` and the intended
        destination here.
        """
        if self.destination is not None or not self.extra_info:
            return None
        return self.extra_info.get("destination", {}).get(self.PENDING_DESTINATION)

    def set_pending_destination(self, target: str):
        """Wait for a destination that is not in the database yet

        The relation keeps its place in the database with an empty
        ``destination``, and the destination it will have in ``extra_info``.
        """
        extra_info = dict(self.extra_info or {})
        # the same information the import keeps for a destination element
        destination = dict(extra_info.get("destination") or {})
        destination.setdefault("kleio_element_name", "destination")
        destination.setdefault("kleio_element_class", "destination")
        destination.setdefault("entity_attr_name", "destination")
        destination.setdefault("entity_column_class", "destination")
        destination[self.PENDING_DESTINATION] = target
        extra_info["destination"] = destination
        self.extra_info = extra_info
        self.destination = None

    def clear_pending_destination(self):
        """The destination was imported: the relation no longer waits for it"""
        destination = (self.extra_info or {}).get("destination")
        if not destination or self.PENDING_DESTINATION not in destination:
            return
        extra_info = dict(self.extra_info)
        extra_info["destination"] = {
            key: value for key, value in destination.items() if key != self.PENDING_DESTINATION
        }
        self.extra_info = extra_info

    @property
    def org_class(self):
        return self.org.pom_class

    @property
    def dest_name(self):
        if self.dest_class is None:
            return ""
        elif self.dest_class == "person" or self.dest_class == "object":
            return self.dest.name
        else:
            return self.dest.groupname

    @property
    def org_name(self):
        if self.org_class == "person" or self.org_class == "object":
            return self.org.name
        else:
            return self.org.groupname

    def __repr__(self):
        sr = super().__repr__()
        return (
            f"Relation(id={sr}, "
            f'origin="{self.origin}", '
            f'destination="{self.destination}", '
            f'the_type="{self.the_type}", '
            f'the_value="{self.the_value}", '
            f'the_date="{self.the_date}", '
            f"obs={self.obs}"
            f")"
        )

    def __str__(self):
        return self.to_kleio()

    def to_kleio(self, ident="", **kwargs):  # pylint: disable=arguments-differ

        outgoing = kwargs.get("outgoing", True)
        if outgoing:
            if self.the_type == "function-in-act":
                function = self.the_value
                act_type = self.dest.groupname
                act_date = self.dest.the_date
                act_id = self.dest.id

                s = f"{ident}rel$function-in-act/{function}/{act_type}/{act_id}/{ftld(act_date)}"
                if self.the_line is not None:
                    s += f"/obs=line: {self.the_line}"
                return s

            if self.the_type == "identification":
                # a relation waiting for its destination still says which one
                destination = self.destination or self.pending_destination
                return f"{ident}rel$identification/{self.the_value}/{self.dest_name}/{destination}/{ftld(self.the_date)}"

            if self.dest is not None:
                if self.dest.pom_class in [
                    "person",
                    "object",
                    "geoentity",
                ]:
                    relname = self.dest.name
                else:
                    relname = self.dest.groupname
            else:
                relname = "*missing*"
            label = "rel"
        else:  # incoming relation

            if self.org is not None and self.org.pom_class in [
                "person",
                "object",
                "geoentity",
            ]:
                relname = self.org.name
            else:
                relname = self.org.groupname
            label = "<rel"

        r = (
            f"{ident}{label}${kleio_escape(self.the_type)}/"
            f"{quote_long_text(self.the_value)}/"
            f"{kleio_escape(relname)}/{self.origin}/{ftld(self.the_date)}"
        )
        if self.obs is not None and len(self.obs.strip()) > 0:
            r = f"{r}/obs={quote_long_text(self.obs)}"
        return r

    def to_markdown(self, **kwargs):
        """Convert the relation to a markdown representation."""
        return (
            f"**Type:** {self.the_type}\n"
            f"**Value:** {self.the_value}\n"
            f"**Origin:** {self.org_name} ({self.origin})\n"
            f"**Destination:** {self.dest_name} ({self.destination or self.pending_destination})\n"
            f"**Date:** {ftld(self.the_date)}\n"
            f"**Observation:** {self.obs or 'None'}\n"
        )


Entity.rels_out = relationship(
    "Relation", foreign_keys=[Relation.origin], back_populates="dest"
)

Entity.rels_in = relationship(
    "Relation", foreign_keys=[Relation.destination], back_populates="org"
)
