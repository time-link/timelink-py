"""A same_as to an occurrence of a source imported later must not be lost (issue 115).

``xsame_as`` relates occurrences of two sources. Whichever source is
imported first, the relation must end with its two occurrences linked to the
same real entity. When the other occurrence is not in the database yet the
relation waits for it, with a warning, and
``KleioHandler.resolve_pending_same_as`` makes the link at the end of the
import that brings it.

The translations are written by ``tests.kleio_import_helpers``, so the tests
run without a Kleio server.

Check tests/__init__.py for parameters

"""

from collections import defaultdict

import pytest

from tests import skip_on_github_actions
from tests.kleio_import_helpers import (
    DECLARATIONS,
    PERSONS,
    SAMEAS,
    TARGETS,
    import_xml,
    links,
    real_entity_of,
    source_xml,
    test_set,
    write_sameas,
    write_targets,
)
from timelink.api.models.rentity import OccurenceTypeError, REntity
from timelink.api.models.relation import Relation

# https://docs.pytest.org/en/latest/how-to/skipping.html
pytestmark = skip_on_github_actions

# ki-s3 = ki-t1 is declared in ki-sameas; ki-t1 lives in ki-targets
CROSS_FILE = "ki-s3-rela2"

EXPECTED_CLUSTERS = {
    frozenset({"ki-s1", "ki-s2"}),
    frozenset({"ki-s3", "ki-t1"}),
    frozenset({"ki-s5", "ki-s6"}),
}


def relation_state(database, relation_id):
    """(origin, destination, destination waited for) of a relation, or None"""
    with database.session() as session:
        relation = session.get(Relation, relation_id)
        if relation is None:
            return None
        return relation.origin, relation.destination, relation.pending_destination


def clusters(database) -> set:
    """The occurrences that each user put together, whatever their real entity ids"""
    together = defaultdict(set)
    for user, rid, occurrence, *_ in links(database):
        together[(user, rid)].add(occurrence)
    return {frozenset(occurrences) for occurrences in together.values()}


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_a_target_imported_later_is_linked_when_it_arrives(empty_db, tmp_path):
    """The declaring source is imported first, when nothing can be linked yet"""
    stats = import_xml(empty_db, write_sameas(tmp_path))

    assert stats["nerrors"] == 0, stats["errors"]
    assert real_entity_of(empty_db, "ki-s3") is None
    assert relation_state(empty_db, CROSS_FILE) == ("ki-s3", None, "ki-t1")

    stats = import_xml(empty_db, write_targets(tmp_path))

    assert stats["nerrors"] == 0, stats["errors"]
    rid = real_entity_of(empty_db, "ki-s3")
    assert rid is not None
    assert real_entity_of(empty_db, "ki-t1") == rid
    assert relation_state(empty_db, CROSS_FILE) == ("ki-s3", "ki-t1", None)
    # the link says which relation made it, and the source that declares it
    deferred = [link for link in links(empty_db) if link[2] == "ki-t1"]
    assert len(deferred) == 1
    assert deferred[0][0] == "user"
    assert deferred[0][4] == f"same_as('{CROSS_FILE}', 'deferred')"
    assert deferred[0][5] == SAMEAS


@pytest.mark.parametrize("first", [SAMEAS, TARGETS])
@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_links_do_not_depend_on_the_order_of_import(empty_db, tmp_path, first):
    paths = {SAMEAS: write_sameas(tmp_path), TARGETS: write_targets(tmp_path)}
    second = next(name for name in paths if name != first)

    for name in (first, second):
        stats = import_xml(empty_db, paths[name])
        assert stats["nerrors"] == 0, stats["errors"]

    assert clusters(empty_db) == EXPECTED_CLUSTERS


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_a_relation_waits_for_its_target_without_being_an_error(empty_db, tmp_path):
    stats = import_xml(empty_db, write_sameas(tmp_path))

    assert stats["nerrors"] == 0, stats["errors"]
    assert stats["nwarnings"] == 1
    assert CROSS_FILE in stats["warnings"][0]
    assert "ki-t1" in stats["warnings"][0]
    assert relation_state(empty_db, CROSS_FILE) == ("ki-s3", None, "ki-t1")

    # an unrelated import leaves it waiting
    other = tmp_path / "ki-other.xml"
    other.write_text(source_xml("ki-other", [("ki-o1", "Other One")]))
    stats = import_xml(empty_db, other)

    assert stats["nerrors"] == 0, stats["errors"]
    assert relation_state(empty_db, CROSS_FILE) == ("ki-s3", None, "ki-t1")


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_reimporting_the_declaring_source_keeps_one_relation_waiting(empty_db, tmp_path):
    sameas = write_sameas(tmp_path)

    for _ in range(2):
        stats = import_xml(empty_db, sameas)
        assert stats["nerrors"] == 0, stats["errors"]
        assert relation_state(empty_db, CROSS_FILE) == ("ki-s3", None, "ki-t1")
    with empty_db.session() as session:
        assert session.query(Relation).filter(Relation.origin == "ki-s3").count() == 1

    import_xml(empty_db, write_targets(tmp_path))

    assert real_entity_of(empty_db, "ki-s3") == real_entity_of(empty_db, "ki-t1")
    assert relation_state(empty_db, CROSS_FILE) == ("ki-s3", "ki-t1", None)
    assert len([link for link in links(empty_db) if link[2] == "ki-s3"]) == 1


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_a_same_as_whose_origin_is_not_in_its_source_is_an_error(empty_db, tmp_path):
    """The origin is in the source that declares the relation: if it is not there, the source is wrong"""
    broken = tmp_path / "ki-broken.xml"
    broken.write_text(source_xml("ki-broken", [("ki-b1", "Broken One")], [("ki-b1-rela9", "ki-no-such", "ki-b1")]))

    stats = import_xml(empty_db, broken)

    # PostgreSQL rejects the relation row too, with its foreign key on the origin
    assert any("ki-b1-rela9" in error and "ki-no-such" in error for error in stats["errors"]), stats["errors"]
    assert real_entity_of(empty_db, "ki-b1") is None


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_a_target_that_leaves_its_source_leaves_the_relation_waiting(empty_db, tmp_path):
    targets, sameas = write_targets(tmp_path), write_sameas(tmp_path)
    for path in (targets, sameas):
        import_xml(empty_db, path)
    rid = real_entity_of(empty_db, "ki-s3")
    assert real_entity_of(empty_db, "ki-t1") == rid

    # ki-t1 leaves ki-targets
    shorter = tmp_path / "ki-targets-shorter.xml"
    shorter.write_text(source_xml(TARGETS, [("ki-t2", "Target Two")]))
    stats = import_xml(empty_db, shorter)

    assert stats["nerrors"] == 0, stats["errors"]
    assert relation_state(empty_db, CROSS_FILE) == ("ki-s3", None, "ki-t1")
    assert real_entity_of(empty_db, "ki-s3") == rid
    assert real_entity_of(empty_db, "ki-t1") is None

    # and comes back
    stats = import_xml(empty_db, targets)

    assert stats["nerrors"] == 0, stats["errors"]
    assert relation_state(empty_db, CROSS_FILE) == ("ki-s3", "ki-t1", None)
    assert real_entity_of(empty_db, "ki-t1") == rid


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_a_relation_that_cannot_be_linked_does_not_stop_the_others(empty_db, tmp_path, monkeypatch):
    sameas = tmp_path / "ki-sameas.xml"
    sameas.write_text(source_xml(SAMEAS, PERSONS, DECLARATIONS + [("ki-s4-rela4", "ki-s4", "ki-t2")]))
    stats = import_xml(empty_db, sameas)
    assert stats["nerrors"] == 0, stats["errors"]

    same_as = REntity.same_as

    def failing_same_as(id1, id2, **kwargs):
        "The cross-source declaration s3 = t1 cannot be linked"
        if {id1, id2} == {"ki-s3", "ki-t1"}:
            raise OccurenceTypeError("simulated failure")
        return same_as(id1, id2, **kwargs)

    monkeypatch.setattr(REntity, "same_as", failing_same_as)

    stats = import_xml(empty_db, write_targets(tmp_path))

    assert stats["nerrors"] == 1
    assert CROSS_FILE in stats["errors"][0]
    assert real_entity_of(empty_db, "ki-s4") == real_entity_of(empty_db, "ki-t2") is not None
    assert relation_state(empty_db, "ki-s4-rela4") == ("ki-s4", "ki-t2", None)
    # the one that failed keeps waiting
    assert relation_state(empty_db, CROSS_FILE) == ("ki-s3", None, "ki-t1")


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_a_waiting_relation_keeps_saying_which_occurrence_it_waits_for(empty_db, tmp_path):
    import_xml(empty_db, write_sameas(tmp_path))

    with empty_db.session() as session:
        relation = session.get(Relation, CROSS_FILE)
        assert relation.destination is None
        assert relation.pending_destination == "ki-t1"
        assert "ki-t1" in relation.to_kleio()
        assert "ki-t1" in relation.to_markdown()


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_a_relation_left_by_an_older_import_is_linked_when_its_target_arrives(empty_db, tmp_path, request):
    """Imports before the waiting relations stored the relation with a destination that did not exist

    SQLite accepts such a row; PostgreSQL rejects it with its foreign key.
    """
    if request.node.callspec.params["empty_db"][0] != "sqlite":
        pytest.skip("PostgreSQL does not accept a relation to an occurrence that is not in the database")
    import_xml(empty_db, write_sameas(tmp_path))
    with empty_db.session() as session:
        relation = session.get(Relation, CROSS_FILE)
        relation.destination = "ki-t1"
        relation.clear_pending_destination()
        session.commit()
    assert relation_state(empty_db, CROSS_FILE) == ("ki-s3", "ki-t1", None)

    # an import while the target is still missing takes care of the relation
    other = tmp_path / "ki-other.xml"
    other.write_text(source_xml("ki-other", [("ki-o1", "Other One")]))
    stats = import_xml(empty_db, other)
    assert stats["nerrors"] == 0, stats["errors"]
    assert relation_state(empty_db, CROSS_FILE) == ("ki-s3", None, "ki-t1")

    stats = import_xml(empty_db, write_targets(tmp_path))

    assert stats["nerrors"] == 0, stats["errors"]
    assert real_entity_of(empty_db, "ki-s3") == real_entity_of(empty_db, "ki-t1") is not None
