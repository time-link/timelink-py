import copy
import logging
from datetime import datetime, timezone
from enum import Enum
from typing import List, Optional

from sqlalchemy import delete, func, or_, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from timelink.api.models.base import Entity as EntityTL
from timelink.api.models.base import LinkStatus as STATUS
from timelink.api.models.base import Person as PersonTL
from timelink.api.models.base import Relation as RelationTL
from timelink.api.models.base import REntity
from timelink.api.models.base_mappings import (
    pom_som_base_mappings as pom_som_base_mappingsTL,
)
from timelink.api.models.pom_som_mapper import (
    PomClassAttributes as PomClassAttributesTL,
)
from timelink.api.models.pom_som_mapper import PomSomMapper as PomSomMapperTL
from timelink.api.models.rentity import BLink as BLinkTL
from timelink.api.models.rentity import Link as LinkTL
from timelink.api.models.rentity import OccurrenceMissingError
from timelink.api.models.rentity import REntity as REntityTL
from timelink.api.models.system import KleioImportedFile as KleioFileTL
from timelink.kleio.groups import KGroup
from timelink.mhk.models.db import pom_som_base_mappings as pom_som_base_mappingsMHK
from timelink.mhk.models.entity import Entity as EntityMHK
from timelink.mhk.models.person import Person as PersonMHK
from timelink.mhk.models.pom_som_mapper import (
    PomClassAttributes as PomClassAttributesMHK,
)
from timelink.mhk.models.pom_som_mapper import PomSomMapper as PomSomMapperMHK
from timelink.mhk.models.relation import Relation as RelationMHK
from timelink.mhk.models.system import KleioImportedFile as KleioFileMHK


class KleioContext(Enum):
    """Kleio context enumeration"""

    START = (1,)
    KLEIO = (2,)
    CLASS = (3,)
    GROUP = (4,)
    ELEMENT = (5,)
    CORE = (6,)
    COMMENT = 7
    ORIGINAL = 8


class KleioHandler:
    """This class handles the import of data from a Kleio XML file into a Timelink database.

    It implements an interface to the SAX parser that reads the XML file and
    generates Kleio events. The KleioHandler class processes these events and
    stores the data in the Timelink database.

    The events are:
        newKleioFile:  start of a new Kleio file
        newClass:  definition of a new class (mapping between SOM and POM)
        newGroup:  a new kleio Group
        newRelation:  a new meta relation between kleio groups such as same_as
    """

    pom_som_base_mappings = None
    pom_som_mapper = None
    pom_class_attributes = None
    entity_model = None
    person_model = None
    kleio_file_model = None
    model_type: str = None
    postponed_relations = []
    sources_in_file = []
    xrelations = {}
    xlinks = {}
    errors = []
    warnings = []
    kleio_file_origin = None
    kleio_file = None
    kleio_file_name = None
    kleio_structure = None
    kleio_translator = None
    kleio_when = None
    kleio_context = None
    pom_som_cache = dict()
    kleio_file_is_aregister = False
    last_group_line = None

    def __init__(self, session: Session, mode="TL", user="user"):
        """
        Arguments:
            session: a SQLAlchemy session
            mode: the mode of the import, either 'TL'(Timelink) or 'MHK'
            user: the user that is importing the data, used for same as ownership

        """
        logging.debug("KleioHandler.__init__: mode=%s user=%s", mode, user)
        self.session = session
        self.user = user
        self.kleio_file_is_aregister = False
        self.kleio_source_id = None
        self.aregister_id = None
        self.xrefs = {}
        self.xlinks = {}
        self.last_group_line = None
        # same_as relations of the file waiting for an occurrence of a
        # source not imported yet: (relation id, origin, destination, line)
        self.pending_same_as = []
        # import information of the rows of this file before the import
        self.previous_imports = {}
        if mode == "TL":
            self.pom_som_base_mappings = pom_som_base_mappingsTL
            self.pom_som_mapper = PomSomMapperTL
            self.pom_class_attributes = PomClassAttributesTL
            self.pom_class_attributes = PomClassAttributesTL
            self.entity_model = EntityTL
            self.person_model = PersonTL
            self.relation_model = RelationTL
            self.rentity_model = REntityTL
            self.link_model = LinkTL
            self.kleio_file_model = KleioFileTL
            self.model_type = "TL"
        elif mode == "MHK":
            self.pom_som_base_mappings = pom_som_base_mappingsMHK
            self.pom_som_mapper = PomSomMapperMHK
            self.pom_class_attributes = PomClassAttributesMHK
            self.entity_model = EntityMHK
            self.person_model = PersonMHK
            self.relation_model = RelationMHK
            self.kleio_file_model = KleioFileMHK
            self.model_type = "MHK"
        else:
            raise ValueError(f"Unknown mode {mode}")
        logging.debug(
            "KleioHandler.__init__: initialized model_type=%s", self.model_type
        )

    def save_source_context(self, source_id):
        """Save all the links and relations pointing to this
        source from other sources because they will be nulled or deleted
        when the source is deleted.

        After import we will restore them.

        This will add to the self.cross_source_references dict

        We use the follow queries to get the external relations to this source:

        ```sql
        SELECT r.id, r.origin, r.destination, r.the_type, r.the_value
                FROM relations r, entities e
                WHERE r.id = e.id
                            AND e.the_source != :source_id
                            AND r.destination IN
                                (SELECT id
                                 FROM entities e2
                                 WHERE e2.id = r.destination
                                       e2.the_source = :source_id
                                        AND e2.the_source != e.the_source)

        ```
        And to get the links affected by the reimport: those of the
        occurrences of this source, and those that this source declares
        (same_as/xsame_as) for occurrences of other sources:

        ```sql
        SELECT l.id, l.rid, l.entity, l.user, l.rule, l.status, l.source, l.aregister
                FROM links l, entities e
                WHERE l.entity = e.id
                AND (e.the_source = :source_id OR l.source = :source_id);
        ```

        The links are kept in ``self.xlinks`` and copied to the ``blinks``
        table. ``restore_links_declared_by`` creates again, as soon as the
        source is stored, the ones of occurrences of other sources;
        ``restore_saved_links`` creates again, at the end of the import, the
        ones of the occurrences of this source that the import did not rebuild.
        """
        logging.debug("save_source_context: start source_id=%s", source_id)
        # Currently not implemented in MHK Mysql databases
        if self.model_type == "MHK":
            logging.debug(
                "save_source_context: skipped in MHK mode source_id=%s", source_id
            )
            return
        # make a sql alchemy query to get the cross source relations
        # and store them in cross_source_relations
        sql = """select r.id,
                    r.origin,
                    r.destination,
                    r.the_type,
                    r.the_value,
                    r.the_date,
                    e.the_source,
                    e2.the_source as dest_source
                        FROM relations r, entities e, entities e2
                        WHERE r.id = e.id
                            AND r.destination = e2.id
                            AND e2.the_source = :source_id
                            AND e.the_source != e2.the_source
                """
        # https://docs.sqlalchemy.org/en/20/orm/queryguide/select.html#orm-queryguide-selecting-text
        sql_query = (
            text(sql)
            .bindparams(source_id=source_id)
            .columns(
                self.relation_model.id,
                self.relation_model.origin,
                self.relation_model.destination,
                self.relation_model.the_type,
                self.relation_model.the_value,
                self.relation_model.the_date,
                self.entity_model.the_source,
                self.entity_model.the_source.label("dest_source"),
            )
        )
        xrefs = self.session.execute(sql_query).fetchall()

        self.xrelations[source_id] = xrefs
        logging.debug(
            "save_source_context: stored cross-source relations source_id=%s count=%s",
            source_id,
            len(xrefs),
        )

        # get the links that are going to be affected by the reimport
        sql = """
                SELECT l.id, l.rid,l.entity, l.user, l.rule, l.status, l.source as link_source,
                       l.aregister, e.the_source as entity_source
                FROM links l, entities e
                WHERE l.entity = e.id
                AND (e.the_source = :source_id OR l.source = :source_id);

        """
        sql_query = (
            text(sql)
            .bindparams(source_id=source_id)
            .columns(
                self.link_model.id,
                self.link_model.rid,
                self.link_model.entity,
                self.link_model.user,
                self.link_model.rule,
                self.link_model.status,
                self.link_model.source,
                self.link_model.aregister,
                self.entity_model.the_source.label("entity_source"),
            )
        )
        xlinks = self.session.execute(sql_query).fetchall()
        logging.debug(
            "save_source_context: found affected links source_id=%s count=%s",
            source_id,
            len(xlinks),
        )

        # save the links that are going to be affected by the reimport
        for link_id in [link.id for link in xlinks]:
            link = self.session.get(self.link_model, link_id)

            # find a blink for the same rid, entity and user
            # if it exists we do not create a new one

            blink = (
                self.session.query(BLinkTL)
                .filter(
                    BLinkTL.rid == link.rid,
                    BLinkTL.entity == link.entity,
                    BLinkTL.user == link.user,
                )
                .first()
            )

            if blink is None:
                # create a blink with the link information
                blink = BLinkTL(
                    rid=link.rid,
                    entity=link.entity,
                    user=link.user,
                    rule=link.rule,
                    status=link.status,
                    source=link.source,
                    aregister=link.aregister,
                )
            self.session.add(blink)
            self.session.commit()

        # the links as they are before the import; restore_links_declared_by
        # and restore_saved_links create again the ones that would be lost
        self.xlinks[source_id] = xlinks
        logging.debug(
            "save_source_context: completed source_id=%s relations=%s links=%s",
            source_id,
            len(xrefs),
            len(xlinks),
        )

    def restore_source_context(self, source_id):
        """Restore all the links and relations pointing to this
        source from other sources that were saved before the source was deleted

        The relations are restored first; then ``restore_saved_links``
        re-creates the links that the import did not rebuild.

        TODO: is this better here or in Source entity model?
        Reasons for here: at the import level restore only
        makes sense after all the source is imported because
        at the entity level a Source is inserted empty and only
        at the end of the source import it is possible to restore
        the missing links
        """
        logging.debug("restore_source_context: start source_id=%s", source_id)
        if self.model_type == "MHK":
            logging.debug(
                "restore_source_context: skipped in MHK mode source_id=%s", source_id
            )
            return
        relations = self.xrelations[source_id]
        logging.debug(
            "restore_source_context: restoring relations source_id=%s count=%s",
            source_id,
            len(relations),
        )
        for r in relations:
            # we get the relation in other sources that was affect by the reimport
            rel = self.session.get(
                self.relation_model, r.id
            )  # safe because id is on the exernal source
            if rel is not None:
                # this relation should have the destination None
                # because the destination was deleted when the current source
                # was deleted before reimport
                # check that the old destination still exists after reimport
                if rel.destination is not None:
                    # if the relation has a destination it means that it was not affected
                    # by the reimport of the source, but it should
                    # show a warning
                    self.warnings.append(
                        f"WARNING: An external relation {r.id} "
                        f"of type {r.the_type} with value {r.the_value} "
                        f"referred entity {r.destination} in source {r.dest_source} "
                        f"was not affected by reimport of source {source_id}"
                    )
                dest = self.session.get(self.entity_model, r.destination)
                if dest is not None:
                    # if so we restore the relation destination
                    rel.destination = r.destination  # set to the saved value
                    self.session.merge(rel)
                    self.session.commit()

                    # TODO: and now we should process the xsame_as relations
                    if rel.the_type == "identification" and rel.the_value == "same as":
                        try:
                            REntity.same_as(
                                rel.origin,
                                rel.destination,
                                status=STATUS.SOURCE,
                                rule=f"same_as('{self.kleio_file_name}', 'reimported')",
                                source=source_id,
                                session=self.session,
                            )
                            logging.debug(
                                "restore_source_context: restored same_as relation id=%s source_id=%s",
                                r.id,
                                source_id,
                            )
                        except Exception as exc:
                            # this relation is lost, but the rest of the
                            # context of this source must still be restored
                            self.session.rollback()
                            self.errors.append(
                                f"ERROR: {self.kleio_file_name} restoring relation {r.id} "
                                f"of source {r.the_source} after reimport of source {source_id}: "
                                f"{exc.__class__.__name__}: {exc}"
                            )
                elif self.model_type == "TL" and self.is_same_as(rel.the_type, rel.the_value):
                    # the destination left its source: the relation
                    # waits for it, and is linked if it is imported again
                    rel.set_pending_destination(r.destination)
                    self.session.merge(rel)
                    self.session.commit()
                    self.warnings.append(
                        f"WARNING: An external relation {r.id} "
                        f"of type {r.the_type} with value {r.the_value} "
                        f"referred entity {r.destination} in source {r.dest_source} "
                        f"which is not in the database after reimport of source {source_id}; "
                        f"it will be linked if the entity is imported again"
                    )
                else:
                    # if the destination does not exist
                    # we flag the error
                    self.errors.append(
                        f"ERRROR: An external relation {r.id} "
                        f"of type {r.the_type} with value {r.the_value} "
                        f"referred entity {r.destination} which does not exist "
                        f"after reimport of source {source_id}"
                    )
                self.session.commit()
            else:
                # The saved relation in the other source was deleted
                # this should not have happened
                self.errors.append(
                    f"ERRROR: An external relation {r.id} "
                    f"of type {r.the_type} with value {r.the_value} "
                    f"with origin {r.origin} and destination {r.destination}"
                    f"was saved before reimport of source {source_id} "
                    f"but was deleted during reimport."
                )
        self._prune_undeclared_links(source_id)
        restored_links = self.restore_saved_links(source_id)
        logging.debug(
            "restore_source_context: completed source_id=%s restored_links=%s",
            source_id,
            restored_links,
        )

    def restore_saved_links(self, source_id):
        """Re-create the links that the occurrences of this source had before the import.

        ``save_source_context`` recorded every link of an occurrence of this
        source before the old entities were deleted.

        The links that a source declares with same_as/xsame_as have status
        SOURCE and are rebuilt from the relations during the import, so they
        are left alone: the source stays authoritative over them. Nothing
        asserts the other links at import time --- those made by hand in the
        web interface, by ``REntity.make_real``, or by an authority register
        --- so they are created again here from the saved rows, with their
        original real entity, rule, status, source and register.

        A link is not restored when it cannot be kept: the occurrence is no
        longer in the source, its real entity was removed during the import
        (a merge), or the occurrence is already linked for the same user.

        Args:
            source_id: id of the source whose context is being restored

        Returns:
            int: number of links created
        """
        restored = 0
        for link in self.xlinks.get(source_id, []):
            if link.entity_source == source_id and STATUS(link.status) != STATUS.SOURCE:
                restored += self._recreate_link(link)
        return self._commit_restored_links(source_id, "of its occurrences", restored)

    def restore_links_declared_by(self, source_id):
        """Re-create the links that this source declares for occurrences of other sources.

        A same_as/xsame_as of this source can have as target an occurrence of
        another source. The link is not of an occurrence of this source, so
        the import does not rebuild it; on databases that enforce foreign
        keys (PostgreSQL) it is removed for good by the cascade of
        ``links.source`` when the old source is deleted.

        This is called as soon as the new source is stored, so that the
        same_as relations of this file, processed afterwards, find the
        occurrence still linked to its real entity instead of creating a
        new one. At the end of the import ``_prune_undeclared_links``
        removes the links that nothing declares any more.

        Args:
            source_id: id of the source that was just stored

        Returns:
            int: number of links created
        """
        restored = 0
        for link in self.xlinks.get(source_id, []):
            if link.entity_source != source_id:
                restored += self._recreate_link(link)
        return self._commit_restored_links(
            source_id, "it declares for occurrences of other sources", restored
        )

    def _prune_undeclared_links(self, source_id):
        """Remove the links that this source declared for occurrences of other
        sources and that nothing declares any more.

        The sources are the source of truth of same_as: when a source is
        reimported without a same_as, the link it had created must not
        remain. For an occurrence of the source that follows from the
        import, which rebuilds its links from the declarations only. The
        target of the same_as can be an occurrence of another source, which
        is not reimported and keeps its link; it is removed here, unless
        some other same_as still involves that occurrence.

        Args:
            source_id: id of the source whose context is being restored

        Returns:
            int: number of links removed
        """
        removed = 0
        for link in self.xlinks.get(source_id, []):
            if link.entity_source == source_id:
                continue
            declared = (
                self.session.query(self.relation_model.id)
                .filter(
                    func.lower(self.relation_model.the_type) == "identification",
                    func.lower(self.relation_model.the_value) == "same as",
                    or_(
                        self.relation_model.origin == link.entity,
                        self.relation_model.destination == link.entity,
                    ),
                )
                .first()
            )
            if declared is None:
                removed += (
                    self.session.query(self.link_model)
                    .filter(
                        self.link_model.rid == link.rid,
                        self.link_model.entity == link.entity,
                        self.link_model.user == link.user,
                    )
                    .delete(synchronize_session=False)
                )
        try:
            if removed > 0:
                self.session.commit()
        except Exception as exc:
            self.session.rollback()
            removed = 0
            self.errors.append(
                f"ERROR: {self.kleio_file_name} removing the links no longer declared "
                f"by source {source_id} after reimport: {exc.__class__.__name__}: {exc}"
            )
        logging.debug("prune undeclared links of source_id=%s: removed=%s", source_id, removed)
        return removed

    def _recreate_link(self, link) -> bool:
        """Add again a link saved by save_source_context, if it can be kept

        The link is not created when the occurrence no longer exists, when
        its real entity was removed meanwhile (a merge), or when the
        occurrence is already linked for the same user.
        """
        if link.entity is None or self.session.get(self.entity_model, link.entity) is None:
            return False
        if self.session.get(self.rentity_model, link.rid) is None:
            return False
        linked = (
            self.session.query(self.link_model)
            .filter(self.link_model.entity == link.entity, self.link_model.user == link.user)
            .first()
        )
        if linked is not None:
            return False
        self.session.add(
            self.link_model(
                rid=link.rid,
                entity=link.entity,
                user=link.user,
                rule=link.rule,
                status=link.status,
                source=link.source,
                aregister=link.aregister,
            )
        )
        return True

    def _commit_restored_links(self, source_id, what, restored):
        """Commit the links created again for a source and report failures in the import errors"""
        try:
            if restored > 0:
                self.session.commit()
        except Exception as exc:
            self.session.rollback()
            restored = 0
            self.errors.append(
                f"ERROR: {self.kleio_file_name} restoring the links {what} "
                f"of source {source_id} after reimport: {exc.__class__.__name__}: {exc}"
            )
        logging.debug(
            "restore links %s of source_id=%s: saved=%s restored=%s",
            what,
            source_id,
            len(self.xlinks.get(source_id, [])),
            restored,
        )
        return restored

    def newKleioFile(self, attrs):
        """Process a new Kleio file
        #<KLEIO STRUCTURE="/kleio-home/system/conf/kleio/stru/gacto2.str"
                SOURCE="/kleio-home/sources/soure-fontes/sources/1685-1720/baptismos/b1685.cli"
                TRANSLATOR="gactoxml2.str"
                WHEN="2020-8-18 17:10:32"
                OBS="" SPACE="">
        # TODO: should use a subclass for this
        """
        logging.debug("newKleioFile: start source=%s", attrs.get("SOURCE", "<unknown>"))
        self.session.commit()
        self.postponed_relations = []
        self.errors = []
        self.warnings = []
        self.kleio_file = attrs["SOURCE"]
        # extract prefix /kleio-home/ from self.kleio_file
        if self.kleio_file.startswith("/kleio-home/"):
            self.kleio_file = self.kleio_file.replace("/kleio-home/", "")
        # extract name of file from path
        self.kleio_file_name = self.kleio_file.split("/")[-1]
        self.kleio_structure = attrs["STRUCTURE"]
        if self.kleio_structure.startswith("/kleio-home/"):
            self.kleio_structure = self.kleio_structure.replace("/kleio-home/", "")
        self.kleio_translator = attrs["TRANSLATOR"]
        self.kleio_when = attrs["WHEN"]
        self.kleio_file_is_aregister = False
        self.kleio_source_id = None
        self.aregister_id = None
        self.pom_som_cache = dict()
        self.sources_in_file = []
        self.xrefs = {}
        self.xlinks = {}
        self.pending_same_as = []
        self.previous_imports = {}
        self.last_group_line = None
        logging.debug(
            "newKleioFile: initialized file=%s structure=%s translator=%s when=%s",
            self.kleio_file,
            self.kleio_structure,
            self.kleio_translator,
            self.kleio_when,
        )
        # mark that the file is being imported by nulling the imported date
        # of its rows. The same file has a row per path when it is imported
        # through Kleio servers with different kleio_homes, and a file whose
        # import did not complete must be reported as needing import
        # whichever of its paths is checked (see get_import_status).
        for kfile in (
            self.session.query(self.kleio_file_model)
            .filter(self.kleio_file_model.name == self.kleio_file_name)
            .all()
        ):
            logging.debug(
                "newKleioFile: resetting prior import info file=%s", kfile.path
            )
            self.previous_imports[kfile.path] = (
                kfile.imported,
                kfile.imported_string,
            )
            kfile.imported = None
            kfile.imported_string = None
        self.session.commit()

    def newClass(
        self,
        psm: PomSomMapperTL | PomSomMapperMHK,
        attrs: List[PomClassAttributesTL | PomClassAttributesMHK],
    ):
        """Process a new class definition

        Send imported definition of a new class to the database.

        """

        line_info = (
            f" line {self.last_group_line}" if self.last_group_line is not None else ""
        )
        logging.debug(
            "newClass: start class_id=%s model_type=%s attrs=%s%s",
            psm.id,
            self.model_type,
            len(attrs),
            line_info,
        )

        if self.model_type == "TL":
            # new code in Timelink
            logging.debug(
                "newClass: delegating import_pom_som_class class_id=%s", psm.id
            )
            self.pom_som_mapper.import_pom_som_class(psm, attrs, self.session)
            return
        # from here own legacy code for MHK

        if psm.id in self.pom_som_base_mappings.keys():
            # we do not allow redefining of base mappings
            # TODO needs rethinking see #53
            logging.debug("Skipping base mapping %s", psm.id)
            orm_class = self.entity_model.get_orm_for_pom_class(psm.id)
            if orm_class is not None:
                self.pom_som_mapper.group_orm_models[psm.group_name] = orm_class
                logging.debug(
                    "newClass: mapped base group to ORM class_id=%s group_name=%s",
                    psm.id,
                    psm.group_name,
                )
            return

        # if we import mapping from local file we also skip those
        # the importer should check at the beggining if local mappings
        # are available before starting the file import
        # we need a function check_local_mappings() that returns a list
        # of mappings available in the local file system.
        # if psm.id in check_local_mappings(): return

        session = self.session

        # check if we have this class defined in the database.
        existing_psm: PomSomMapperTL | PomSomMapperMHK | None = session.get(
            self.pom_som_mapper, psm.id
        )
        if existing_psm is not None:  # class exists: delete, insert again
            try:
                logging.debug("Deleting existing class %s", psm.id)
                session.commit()
                stmt = delete(self.pom_class_attributes).where(
                    self.pom_class_attributes.the_class == psm.id
                )
                session.execute(stmt)
                session.delete(existing_psm)
                session.commit()
            except Exception as e:
                session.rollback()
                self.errors.append(
                    f"ERROR: {self.kleio_file_name}{line_info} "
                    f"deleting class {psm.id}: {e.__class__.__name__}: {e}"
                )

        # now we add the new mapping
        try:
            logging.debug("Adding class %s", psm.id)
            session.add(psm)
            for class_attr in attrs:
                session.add(class_attr)
            session.commit()
        except Exception as e:
            session.rollback()
            self.errors.append(
                f"ERROR: {self.kleio_file_name}{line_info} "
                f"adding class {psm.id}: {e.__class__.__name__}: {e}"
            )
        # ensure that the table and ORM classes are created
        try:
            psm.ensure_mapping(session)
            session.commit()
            logging.debug("newClass: ensured ORM mapping class_id=%s", psm.id)
        except Exception as e:
            session.rollback()
            self.errors.append(
                f"ERROR: {self.kleio_file_name}{line_info} "
                f"creating ORM mapping for class {psm.id}: {e.__class__.__name__}: {e}"
            )

    def newGroup(self, group: KGroup):
        # Keep the source line of the most recently processed group so later
        # parser callbacks (e.g. newRelation/newClass) can report location.
        self.last_group_line = group.line
        logging.debug(
            "newGroup: start group=%s$%s class=%s line=%s",
            group.kname,
            group.id,
            group.pom_class_id,
            group.line,
        )

        # get the PomSomMapper
        # pass storeKGroup
        pom_mapper_for_group: PomSomMapperTL | PomSomMapperMHK
        try:
            if group.pom_class_id in self.pom_som_cache.keys():
                pom_mapper_for_group = self.pom_som_cache[group.pom_class_id]
            else:
                pom_mapper_for_group = self.pom_som_mapper.get_pom_class(
                    group.pom_class_id, self.session
                )
            if pom_mapper_for_group is None:
                raise ValueError(
                    f"Could not find PomSomMapper for class {group.pom_class_id}"
                )
            self.pom_som_cache[group.pom_class_id] = (
                pom_mapper_for_group  # TODO redundant?
            )
        except Exception as exc:
            self.errors.append(
                f"ERROR: {self.kleio_file_name} {str(group.line)}"
                f" finding PomSomMapper for class "
                f"{group.pom_class_id}: {exc.__class__.__name__}: {exc}"
            )
            return

        # store the current source id into the group
        group.source_id = self.kleio_source_id

        # check if pom_mapper_for_group is attached to the session
        if not self.session.object_session(pom_mapper_for_group):
            self.session.add(pom_mapper_for_group)

        if group.pom_class_id == "act":  # TODO should be .extends("act")
            logging.debug(f"{group._name}${group.id}")

        if (
            pom_mapper_for_group.id == "aregister"
        ):  # TODO should be .extends("aregister")
            self.kleio_file_is_aregister = True  # current file is an authority register
            self.aregister_id = str(group.id.core)

        if pom_mapper_for_group.id == "source":  # TODO should be .extends("source")
            self.kleio_source_id = str(group.id.core)
            group.source_id = self.kleio_source_id
            self.sources_in_file.append(self.kleio_source_id)
            logging.debug(
                "newGroup: detected source group source_id=%s", self.kleio_source_id
            )
            # We need to save all the links and relations pointing to this
            # source from other sources because they will be nulled or deleted
            # when the source is deleted
            # after import we will restore them for the entities that are restored
            # in this import
            self.save_source_context(self.kleio_source_id)

        if pom_mapper_for_group.id == "relation":  # TODO should be .extends("relation")
            # it can happen that the destination of a relation
            #  is not yet in the database (forward reference in relation)
            #  In this case we postpone the storing of the relation
            # until the end of file
            exits_dest_rel = self.session.get(
                self.entity_model,
                group.get_element_by_name_or_class("destination").core,
            )
            if exits_dest_rel is None:
                self.postponed_relations.append(
                    (pom_mapper_for_group.id, copy.deepcopy(group))
                )
                logging.debug(
                    "newGroup: postponed relation group=%s$%s pending_count=%s",
                    group.kname,
                    group.id,
                    len(self.postponed_relations),
                )
            else:
                try:
                    pom_mapper_for_group.store_KGroup(group, self.session)
                    logging.debug(
                        "newGroup: stored relation group=%s$%s", group.kname, group.id
                    )
                except Exception as exc:
                    self.session.rollback()
                    self.errors.append(
                        f"ERROR: {self.kleio_file_name} {str(group.line)} "
                        f"storing group {group.kname}${group.id}: "
                        f"{exc.__class__.__name__}: {exc}"
                    )
                    self.session.rollback()
        else:
            # we have the POM class, less check special cases
            try:
                pom_mapper_for_group.store_KGroup(group, self.session)
                logging.debug("newGroup: stored group=%s$%s", group.kname, group.id)
                if pom_mapper_for_group.id == "source":  # TODO should be .extends("source")
                    # the old source is gone: what it declares for other
                    # sources must be linked again before its same_as
                    # relations are processed
                    self.restore_links_declared_by(self.kleio_source_id)
            except IntegrityError as ierror:
                logging.error(
                    f"ERROR: {self.kleio_file_name} line {str(group.line)} "
                    f"integrity error {group.kname}${group.id}: {ierror}",
                    stacklevel=3,
                )
                self.errors.append(
                    f"ERROR: {self.kleio_file_name} line {str(group.line)} "
                    f"** integrity error {group.kname}${group.id}: {ierror}"
                )
                self.session.rollback()

            except Exception as exc:
                logging.error(
                    f"ERROR: {self.kleio_file_name} line {str(group.line)} "
                    f"storing group {group.kname}${group.id}: {exc.__class__.__name__}: {exc}",
                    stacklevel=3,
                )
                self.session.rollback()
                self.errors.append(
                    f"ERROR: {self.kleio_file_name} line {str(group.line)} "
                    f"storing group {group.kname}${group.id}: {exc.__class__.__name__}: {exc}"
                )

    def newRelation(self, attrs):
        """Process a new (Meta) relation

        Currently there are two types of metadata relations,
        both related to processing same as relations:

        1. same_as:  register the same_as and xsame_as elements
                    in groups
        ```xml
        <RELATION ID="__-sa-deh-joao-barradas-rela6"
            ORG="sa-deh-joao-barradas-per1-11"
            DEST="sa-deh-matteo-ricci"
            TYPE="META"
            VALUE="same_as"/>
        ```

        2. attach_to_rentity:  used in authority registers to register
                                existing real entities to the register
        ```xml
            <RELATION ID="rp-31-occ1"
                    REGISTER="real-entities-toliveira"
                    USER="toliveira"
                    ORG="deh-paul-lieou"
                    DEST="rp-31"
                    TYPE="META"
                    VALUE="attach_to_rentity" />
        ```
        """
        rel_id = attrs["ID"]
        rel_origin = attrs["ORG"]
        rel_dest = attrs["DEST"]
        rel_value = attrs["VALUE"]
        rel_register = attrs.get("REGISTER", None)
        rel_user = attrs.get("USER", None)
        line_info = (
            f" line {self.last_group_line}" if self.last_group_line is not None else ""
        )
        logging.debug(
            "newRelation: start relation_id=%s value=%s origin=%s destination=%s%s",
            rel_id,
            rel_value,
            rel_origin,
            rel_dest,
            line_info,
        )

        if rel_value == "same_as":
            self.session.commit()

            # register the same_as relation

            report = (
                f"ERROR: {self.kleio_file_name}{line_info} "
                f"processing same_as relation {rel_id}"
            )
            try:
                REntity.same_as(
                    rel_origin,
                    rel_dest,
                    status=STATUS.SOURCE,
                    rule=f"same_as('{self.kleio_file_name}')",
                    source=self.kleio_source_id,
                    session=self.session,
                )
                self.session.commit()
                logging.debug("newRelation: processed same_as relation_id=%s", rel_id)
            except OccurrenceMissingError as exc:
                self.session.rollback()
                if self.model_type == "MHK":
                    self.errors.append(f"{report}: {exc.__class__.__name__}: {exc}")
                    return
                # an occurrence of a source not imported yet (xsame_as) is
                # not an error of this source: the relation waits for it and
                # resolve_pending_same_as makes the link when it exists
                self.pending_same_as.append((rel_id, rel_origin, rel_dest, line_info))
                logging.debug(
                    "newRelation: same_as relation_id=%s waits for its occurrences",
                    rel_id,
                )
            except Exception as exc:
                self.errors.append(f"{report}: {exc.__class__.__name__}: {exc}")
                self.session.rollback()
                return

        elif rel_value == "attach_to_rentity":
            # register the attach_to_rentity relation
            self.session.commit()
            logging.debug(
                "newRelation: processing attach_to_rentity relation_id=%s", rel_id
            )
            rentity = self.session.get(REntity, rel_dest)
            if rentity is None:
                error_msg = (
                    f"ERROR: {self.kleio_file_name}{line_info} "
                    f"processing attach_to_rentity relation {rel_id}: "
                    f"Real entity {rel_dest} not found"
                )
                logging.error(error_msg)
                self.errors.append(error_msg)
                self.session.rollback()
                return
            try:
                rentity.attach_occurrence(
                    occ_id=rel_origin,
                    user=rel_user,
                    status=rentity.status,
                    rule=f"attach_to_rentity('{rel_register}')",
                    aregister=self.aregister_id,
                )
                self.session.commit()
                logging.debug("newRelation: attached occurrence relation_id=%s", rel_id)
            except Exception as exc:
                msg = (
                    f"ERROR: {self.kleio_file_name}{line_info} "
                    f"processing attach_to_rentity relation {rel_id}: {exc.__class__.__name__}: {exc}"
                )
                logging.error(msg)
                self.errors.append(msg)
                self.session.rollback()
                return

        else:  # unknown relation
            self.errors.append(
                f"ERROR: {self.kleio_file_name}{line_info} "
                f"unknown relation type {rel_value}"
            )
            self.session.rollback()

    @staticmethod
    def is_same_as(the_type, the_value) -> bool:
        """Whether a relation is a same_as, the identification that links occurrences"""
        return the_type == "identification" and the_value == "same as"

    def _group_is_same_as(self, pom_mapper_id: str, group: KGroup) -> bool:
        """Whether a relation group is a same_as (see ``is_same_as``)"""
        if self.model_type == "MHK" or pom_mapper_id != "relation":
            return False
        the_type = group.get_element_by_name_or_class("type")
        the_value = group.get_element_by_name_or_class("value")
        return (
            the_type is not None
            and the_value is not None
            and self.is_same_as(str(the_type.core), str(the_value.core))
        )

    def _missing_same_as_target(
        self, pom_mapper_id: str, group: KGroup
    ) -> Optional[str]:
        """The destination of a postponed same_as relation that is still not in the database"""
        if not self._group_is_same_as(pom_mapper_id, group):
            return None
        destination = group.get_element_by_name_or_class("destination")
        if destination is None or not destination.core:
            return None
        if self.session.get(self.entity_model, destination.core) is not None:
            return None
        return destination.core

    def _store_pending_same_as(
        self, pom_mapper: PomSomMapperTL, group: KGroup, target: str
    ):
        """Store a same_as relation whose destination is not in the database yet

        The relation is kept with an empty destination, which the database
        accepts, and the intended destination in its extra_info.
        resolve_pending_same_as completes it, and makes the link, when the
        destination is imported.
        """
        relation = pom_mapper.kgroup_to_entity(group, self.session)
        previous = self.session.get(relation.__class__, relation.id)
        if previous is not None:
            self.session.delete(previous)
            self.session.commit()
        relation.set_pending_destination(target)
        self.session.add(relation)
        self.session.commit()

    def _link_same_as(
        self, origin: str, target: str, source, relation=None
    ) -> bool:
        """Make the link of a same_as that waited for an occurrence

        ``relation`` is the row of the relation in the database, when the
        translation has one; it is completed with the destination. Returns
        False when an occurrence is still missing or the link failed.
        """
        if (
            self.session.get(self.entity_model, origin) is None
            or self.session.get(self.entity_model, target) is None
        ):
            return False
        relation_id = relation.id if relation is not None else origin + " = " + target
        try:
            REntity.same_as(
                origin,
                target,
                status=STATUS.SOURCE,
                rule=f"same_as('{relation_id}', 'deferred')",
                source=source,
                session=self.session,
            )
            if relation is not None:
                relation.destination = target
                relation.clear_pending_destination()
            self.session.commit()
            logging.debug("_link_same_as: linked %s to %s (relation %s)", origin, target, relation_id)
            return True
        except Exception as exc:
            # this relation is lost for now; the others must still be linked
            self.session.rollback()
            self.errors.append(
                f"ERROR: {self.kleio_file_name} linking same_as relation {relation_id} "
                f"of source {source} from {origin} to {target}: "
                f"{exc.__class__.__name__}: {exc}"
            )
            return False

    def resolve_pending_same_as(self):
        """Link the same_as relations that were waiting for an occurrence

        A same_as whose destination was not in the database when its source
        was imported is stored with an empty destination (see
        ``_store_pending_same_as``). At the end of every import the ones
        whose origin and destination exist now are linked and their relation
        completed: the destination may have arrived in this file, in a later
        file of the same run, or in a later run. The others keep waiting;
        the ones declared by the file being imported are reported.

        An import before this one kept such a relation with a destination
        that was not in the database (SQLite accepts it). When the
        destination is still missing the relation is kept waiting like the
        others, so that it is linked when the destination is imported.
        """
        if self.model_type == "MHK":
            return
        linked = set()
        attempted = set()
        # a destination that is empty (waiting) or names an entity that
        # is not in the database (left its source)
        destination = aliased(self.entity_model)
        waiting = (
            self.session.query(self.relation_model)
            .outerjoin(destination, destination.id == self.relation_model.destination)
            .filter(
                self.relation_model.the_type == "identification",
                self.relation_model.the_value == "same as",
                destination.id.is_(None),
            )
            .all()
        )
        for relation in waiting:
            attempted.add(relation.id)
            target = relation.destination or relation.pending_destination
            if target is None:
                continue
            if self._link_same_as(
                relation.origin, target, relation.the_source, relation
            ):
                linked.add(relation.id)
            elif relation.destination is not None:
                relation.set_pending_destination(target)
                self.session.commit()
        logging.debug(
            "resolve_pending_same_as: waiting=%s linked=%s", len(waiting), len(linked)
        )
        self._report_pending_same_as(linked, attempted)

    def _report_pending_same_as(self, linked: set, attempted: set):
        """Report the same_as declared by this file that are not linked yet

        ``linked`` and ``attempted`` are the relations that the pass above
        dealt with, whether or not the link was made.
        """
        waiting = []
        for rel_id, origin, target, line_info in self.pending_same_as:
            if rel_id in linked:
                continue
            if self.session.get(self.entity_model, origin) is None:
                self.errors.append(
                    f"ERROR: {self.kleio_file_name}{line_info} "
                    f"processing same_as relation {rel_id}: "
                    f"{origin} is not in the database"
                )
            elif rel_id in attempted:
                # its row was dealt with above: it is still waiting, or the
                # link failed and was reported there
                if self.session.get(self.entity_model, target) is None:
                    waiting.append(f"{rel_id} waits for {target}")
            elif self._link_same_as(origin, target, self.kleio_source_id):
                # the translation has the relation without its group
                continue
            else:
                waiting.append(f"{rel_id} waits for {target}")
        if waiting:
            self.warnings.append(
                f"WARNING: {self.kleio_file_name} same_as relations waiting for "
                f"occurrences that are not in the database yet, to be linked when "
                f"their sources are imported: " + "; ".join(waiting)
            )

    def endKleioFile(self):
        """Process end of file: process postponed relations"""
        logging.debug(
            "endKleioFile: start file=%s postponed=%s sources=%s",
            self.kleio_file_name,
            len(self.postponed_relations),
            len(self.sources_in_file),
        )
        # store postponed relations
        postponed = len(self.postponed_relations)
        if postponed > 0:
            log = f"Storing {postponed} postponed relations"
            logging.info(log)
        for pom_mapper_id, group in self.postponed_relations:
            pom_mapper = self.pom_som_mapper.get_pom_class(pom_mapper_id, self.session)
            try:
                target = self._missing_same_as_target(pom_mapper_id, group)
                if target is None:
                    pom_mapper.store_KGroup(group, self.session)
                else:
                    # the destination is in a source not imported yet
                    self._store_pending_same_as(pom_mapper, group, target)
                self.session.commit()
            except IntegrityError as ierror:
                self.errors.append(
                    f"ERROR: {self.kleio_file_name}: {str(group.line)} "
                    f"storing {group.to_kleio()}\n {ierror}"
                )
                self.session.rollback()
            except Exception as exc:
                self.errors.append(
                    f"ERROR: {self.kleio_file_name} {str(group.line)} "
                    f"storing {group.to_kleio()}\n {exc.__class__.__name__}: {exc}"
                )
                self.session.rollback()
        self.postponed_relations = []

        # restore all the links and relations pointing to this
        # source(s) from other sources that were saved before the source was deleted
        # the cross references were saved when a source group was processed
        # TODO: should this go here or to models.Source?
        for source_id in self.sources_in_file:
            self.restore_source_context(source_id)

        # now that every occurrence of this file is stored, the same_as
        # relations that were waiting for one of them can be linked
        self.resolve_pending_same_as()

        # store information on kleio file import
        kfile = self.kleio_file_model(
            path=self.kleio_file,
            name=self.kleio_file_name,
            structure=self.kleio_structure,
            translator=self.kleio_translator,
            # convert date from "2020-8-18 17:10:32" format
            # to datetime object
            translation_date=datetime.strptime(self.kleio_when, "%Y-%m-%d %H:%M:%S"),
            nerrors=len(self.errors),
            nwarnings=len(self.warnings),
        )
        if len(self.errors) > 0:
            s = "\n\n".join(self.errors)
        else:
            s = "No errors"
        kfile.error_rpt = s
        if len(self.warnings) > 0:
            s = "\n\n".join(self.warnings)
        else:
            s = "No warnings"
        kfile.warning_rpt = s
        kfile.imported = datetime.now(timezone.utc)
        kfile.imported_string = datetime.now(timezone.utc).strftime(
            "%Y-%m-%d %H:%M:%S %Z"
        )
        kfile_exists = self.session.get(self.kleio_file_model, kfile.path)
        if kfile_exists is not None:
            self.session.delete(kfile_exists)
            self.session.commit()
        self.session.add(kfile)
        # the rows of this file under other paths were only marked as being
        # imported (see newKleioFile): they keep their import information
        for path, import_info in self.previous_imports.items():
            if path == kfile.path:
                continue
            other = self.session.get(self.kleio_file_model, path)
            if other is not None:
                other.imported, other.imported_string = import_info
        self.session.commit()
        logging.debug(
            "endKleioFile: completed file=%s errors=%s warnings=%s",
            self.kleio_file_name,
            len(self.errors),
            len(self.warnings),
        )
