"""Identifications must survive the reimport of a source.

``KleioHandler.save_source_context`` records, before the entities of a source
are replaced, the relations and links that point to its occurrences, and
``restore_source_context`` puts them back after the import.

The sources are written here as translated XML, so the import runs without a
Kleio server.

Check tests.__init__.py for parameters

"""

import pytest

from tests import skip_on_github_actions
from tests.kleio_import_helpers import (
    DECLARATIONS,
    PERSONS,
    RPERSON_CLASSES,
    SAMEAS,
    empty_real_entities,
    group,
    identifications,
    import_xml,
    kleio,
    links,
    real_entity_of,
    register_xml,
    source_xml,
    test_set,
    write_sources,
)
from timelink import linking
from timelink.api.models.rentity import BLink, LinkStatus, OccurenceTypeError, REntity
from timelink.api.models.relation import Relation

# https://docs.pytest.org/en/latest/how-to/skipping.html
pytestmark = skip_on_github_actions


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_source_declarations_survive_reimport(empty_db, tmp_path):
    """A real entity created from same_as declarations keeps its id when the sources are reimported

    One declaration crosses sources: ki-s3 ~ ki-t1 is declared in ki-sameas
    and its target lives in ki-targets.
    """
    targets, sameas = write_sources(tmp_path)
    import_xml(empty_db, targets)
    import_xml(empty_db, sameas)

    before = links(empty_db)
    assert len({link[1] for link in before}) == 3, "wrong number of real entities"

    stats = import_xml(empty_db, sameas)
    assert stats["nerrors"] == 0, stats["errors"]
    assert identifications(links(empty_db)) == identifications(before)

    stats = import_xml(empty_db, targets)
    assert stats["nerrors"] == 0, stats["errors"]
    assert identifications(links(empty_db)) == identifications(before)
    # the identification relation whose target was reimported points to it again
    with empty_db.session() as session:
        relation = session.get(Relation, "ki-s3-rela2")
        assert relation.destination == "ki-t1"


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_manual_links_survive_reimport(empty_db, tmp_path):
    """Links made by hand, in the web interface or with make_real, are restored after a reimport"""
    targets, sameas = write_sources(tmp_path)
    import_xml(empty_db, targets)
    import_xml(empty_db, sameas)
    with empty_db.session() as session:
        session.expire_on_commit = False
        linked = linking.same_as("ki-s2", "ki-s4", "alice", session).id
        made = REntity.make_real("ki-s4", user="user", status=LinkStatus.MANUAL, session=session).id
    before = identifications(links(empty_db))

    stats = import_xml(empty_db, sameas)

    assert stats["nerrors"] == 0, stats["errors"]
    assert identifications(links(empty_db)) == before
    restored = [link for link in links(empty_db) if link[2] == "ki-s4"]
    assert {(link[0], link[1]) for link in restored} == {("alice", linked), ("user", made)}
    assert all(link[3] == LinkStatus.MANUAL for link in restored)
    assert all(link[4] is not None and link[5] is None for link in restored)
    assert empty_real_entities(empty_db) == []


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_authority_register_links_survive_reimport(empty_db, tmp_path):
    """The occurrences of a real entity of an authority register are linked again after a reimport"""
    targets, sameas = write_sources(tmp_path)
    register = tmp_path / "ki-register.xml"
    register.write_text(register_xml("ki-register", "toliveira", [("rp-9", "Registered person", ["ki-t2", "ki-s1"])]))
    for path in (targets, sameas, register):
        import_xml(empty_db, path)
    before = links(empty_db)
    registered = [link for link in before if link[0] == "toliveira"]
    assert {link[2] for link in registered} == {"ki-t2", "ki-s1"}

    stats = import_xml(empty_db, targets)
    assert stats["nerrors"] == 0, stats["errors"]
    stats = import_xml(empty_db, sameas)
    assert stats["nerrors"] == 0, stats["errors"]
    assert identifications(links(empty_db)) == identifications(before)
    after = [link for link in links(empty_db) if link[0] == "toliveira"]
    assert after == registered
    assert {link[6] for link in after} == {"ki-register"}, "the register of the link is kept"
    assert real_entity_of(empty_db, "ki-t2", "toliveira") == "rp-9"
    assert empty_real_entities(empty_db) == []


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_the_source_stays_authoritative_over_its_declarations(empty_db, tmp_path):
    """A declaration removed from the source is not brought back

    Nor is the link of an occurrence that left the source."""
    targets, sameas = write_sources(tmp_path)
    import_xml(empty_db, targets)
    import_xml(empty_db, sameas)
    assert real_entity_of(empty_db, "ki-s5") is not None

    # the source no longer declares s5 and s6 as the same person
    without_declaration = tmp_path / "ki-sameas-edited.xml"
    without_declaration.write_text(source_xml(SAMEAS, PERSONS, DECLARATIONS[:2]))
    stats = import_xml(empty_db, without_declaration)
    assert stats["nerrors"] == 0, stats["errors"]
    assert real_entity_of(empty_db, "ki-s5") is None
    assert real_entity_of(empty_db, "ki-s6") is None

    # a link made by hand is kept while its occurrences are in the source
    with empty_db.session() as session:
        session.expire_on_commit = False
        kept = linking.same_as("ki-s5", "ki-s6", "alice", session).id
    import_xml(empty_db, without_declaration)
    assert real_entity_of(empty_db, "ki-s5", "alice") == kept
    assert real_entity_of(empty_db, "ki-s6", "alice") == kept

    # s6 leaves the source: its link cannot be kept, the one of s5 is
    without_occurrence = tmp_path / "ki-sameas-shorter.xml"
    without_occurrence.write_text(source_xml(SAMEAS, PERSONS[:5], DECLARATIONS[:2]))
    stats = import_xml(empty_db, without_occurrence)
    assert stats["nerrors"] == 0, stats["errors"]
    assert real_entity_of(empty_db, "ki-s5", "alice") == kept
    assert real_entity_of(empty_db, "ki-s6", "alice") is None


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_real_entity_id_survives_a_merge_and_a_reimport(empty_db, tmp_path):
    """After two real entities are merged by a new declaration, a later reimport keeps the surviving id

    The occurrences of the real entity that disappeared then have two backups
    on SQLite, where nothing removes the old one; the most recent is the
    identification to recover. PostgreSQL removes the old one with the real
    entity, so there the test checks that the id is kept without it.
    """
    targets, sameas = write_sources(tmp_path)
    amended = tmp_path / "ki-sameas-amended.xml"
    amended.write_text(source_xml(SAMEAS, PERSONS, DECLARATIONS + [("ki-s1-rela99", "ki-s1", "ki-s5")]))
    import_xml(empty_db, targets)
    import_xml(empty_db, sameas)
    import_xml(empty_db, sameas)
    import_xml(empty_db, amended)
    merged = real_entity_of(empty_db, "ki-s1")
    assert real_entity_of(empty_db, "ki-s5") == merged
    with empty_db.session() as session:
        backups = session.query(BLink).filter(BLink.user == "user").count()

    import_xml(empty_db, amended)

    assert real_entity_of(empty_db, "ki-s1") == merged
    assert real_entity_of(empty_db, "ki-s5") == merged
    assert empty_real_entities(empty_db) == []
    with empty_db.session() as session:
        # the merged real entity was backed up for the two occurrences that
        # changed real entity; none of the previous backups was discarded
        # by the recovery (the number of backups differs between databases:
        # PostgreSQL removes those of the real entity that disappeared)
        assert session.query(BLink).filter(BLink.user == "user").count() == backups + 2


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_recover_rentity_uses_the_most_recent_backup(empty_db, tmp_path):
    """An occurrence with several backups recovers the real entity it was linked to last"""
    targets, sameas = write_sources(tmp_path)
    import_xml(empty_db, targets)
    import_xml(empty_db, sameas)
    with empty_db.session() as session:
        session.expire_on_commit = False
        first = REntity.make_real("ki-t2", user="user", session=session).id
        second = REntity.make_real("ki-s4", user="user", session=session).id
        # ki-t2 was linked to first, then to second
        session.add(BLink(rid=first, entity="ki-t2", user="user", rule="older", status=LinkStatus.MANUAL))
        session.flush()
        session.add(BLink(rid=second, entity="ki-t2", user="user", rule="newer", status=LinkStatus.MANUAL))
        session.commit()

        assert REntity.recover_rentity("ki-t2", session=session) == second
        assert session.query(BLink).filter(BLink.entity == "ki-t2").count() == 2

        # the older one is used when the real entity of the most recent one is gone
        REntity.delete(second, session=session)
        assert REntity.recover_rentity("ki-t2", session=session) == first


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_repeated_reimports_are_stable(empty_db, tmp_path):
    """Reimporting again changes nothing and creates no duplicate"""
    targets, sameas = write_sources(tmp_path)
    register = tmp_path / "ki-register.xml"
    register.write_text(register_xml("ki-register", "toliveira", [("rp-9", "Registered person", ["ki-t2"])]))
    for path in (targets, sameas, register):
        import_xml(empty_db, path)
    with empty_db.session() as session:
        session.expire_on_commit = False
        linking.same_as("ki-s2", "ki-s4", "alice", session)
    before = identifications(links(empty_db))

    for _ in range(2):
        for path in (targets, sameas):
            stats = import_xml(empty_db, path)
            assert stats["nerrors"] == 0, stats["errors"]

    after = links(empty_db)
    assert identifications(after) == before
    assert len(after) == len(identifications(after))


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_a_relation_that_fails_does_not_abort_the_restore(empty_db, tmp_path, monkeypatch):
    """A same_as that cannot be rebuilt is reported, and the rest of the context is still restored"""
    targets, sameas = write_sources(tmp_path)
    for path in (targets, sameas):
        import_xml(empty_db, path)
    with empty_db.session() as session:
        session.expire_on_commit = False
        kept = linking.same_as("ki-t2", "ki-s4", "alice", session).id

    same_as = REntity.same_as

    def failing_same_as(id1, id2, **kwargs):
        "The cross-source declaration s3 = t1 cannot be rebuilt when the targets are reimported"
        if {id1, id2} == {"ki-s3", "ki-t1"}:
            raise OccurenceTypeError("simulated failure")
        return same_as(id1, id2, **kwargs)

    monkeypatch.setattr(REntity, "same_as", failing_same_as)

    stats = import_xml(empty_db, targets)

    assert stats["nerrors"] == 1, stats["errors"]
    assert "ki-s3-rela2" in stats["errors"][0]
    assert real_entity_of(empty_db, "ki-t2", "alice") == kept
    assert real_entity_of(empty_db, "ki-s4", "alice") == kept
    assert real_entity_of(empty_db, "ki-t1") is None


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_a_cross_file_declaration_dropped_from_the_source(empty_db, tmp_path):
    """A same_as removed from the source no longer identifies its target of another source

    The sources are the source of truth of same_as links. The target is an
    occurrence of another source, which is not reimported, so nothing in the
    import rebuilds it: its link must be removed all the same.
    """
    targets, sameas = write_sources(tmp_path)
    for path in (targets, sameas):
        import_xml(empty_db, path)
    assert real_entity_of(empty_db, "ki-t1") is not None

    # s3 = t1 is no longer declared
    edited = tmp_path / "ki-sameas-edited.xml"
    edited.write_text(source_xml(SAMEAS, PERSONS, DECLARATIONS[:1] + DECLARATIONS[2:]))
    stats = import_xml(empty_db, edited)

    assert stats["nerrors"] == 0, stats["errors"]
    assert real_entity_of(empty_db, "ki-s3") is None
    assert real_entity_of(empty_db, "ki-t1") is None

    # the other declarations are not affected
    assert real_entity_of(empty_db, "ki-s1") == real_entity_of(empty_db, "ki-s2")
    assert real_entity_of(empty_db, "ki-s5") == real_entity_of(empty_db, "ki-s6")


def register_without_status(register_id, user, real_persons):
    """An authority register whose real persons carry no status

    MHK exports a real entity without one when its database had none (most
    of the real persons in the identification files of a living MHK home
    are so); the Kleio translator then leaves the element out altogether.
    ``real_persons`` is a list of (real entity id, description, occurrence ids).
    """
    body = group(
        register_id,
        "identifications",
        "aregister",
        1,
        1,
        1,
        "root",
        [
            ("name", "name", "Test register"),
            ("dbase", "dbase", "test"),
            ("user", "user", user),
            ("date", "date", "20260101"),
            ("mode", "mode", "backup"),
        ],
    )
    for order, (real_id, description, _) in enumerate(real_persons, start=2):
        body += group(
            real_id,
            "rperson",
            "rperson",
            order,
            2,
            order,
            register_id,
            [
                ("sname", "name", description),
                ("sex", "sex", "m"),
                ("description", "name", description),
                ("user", "user", user),
                ("the_class", "the_class", "rperson"),
            ],
        )
    for real_id, _, occurrences in real_persons:
        for occurrence in occurrences:
            body += (
                f'<RELATION ID="{real_id}-{occurrence}" REGISTER="{register_id}" '
                f'USER="{user}" ORG="{occurrence}" DEST="{real_id}" '
                f'TYPE="META" VALUE="attach_to_rentity"/>\n'
            )
    return kleio(register_id, RPERSON_CLASSES + body)


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_real_entities_without_a_status_are_imported(empty_db, tmp_path):
    """A register whose real entities carry no status imports them with the legacy N

    The export of an MHK database leaves the status out when the database had
    none for the real entity. Without a default the import would fail on the
    NOT NULL column and the occurrences would stay unlinked.
    """
    targets, sameas = write_sources(tmp_path)
    for path in (targets, sameas):
        import_xml(empty_db, path)
    real_persons = [("rp-9", "Registered person", ["ki-t2", "ki-s1"]), ("rp-10", "Other person", ["ki-t1"])]
    register = tmp_path / "ki-register.xml"
    register.write_text(register_without_status("ki-register", "toliveira", real_persons))

    stats = import_xml(empty_db, register)

    assert stats["nerrors"] == 0, stats["errors"]
    with empty_db.session() as session:
        for real_id, description, _ in real_persons:
            real = session.get(REntity, real_id)
            assert real is not None, real_id
            assert real.status == LinkStatus.N
            assert real.description == description
    for real_id, _, occurrences in real_persons:
        for occurrence in occurrences:
            assert real_entity_of(empty_db, occurrence, "toliveira") == real_id
