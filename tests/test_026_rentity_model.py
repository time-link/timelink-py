"""Bugs and precedence of the real entity model (REntity).

Pins the fixes to same_as, make_real and generate_id: the requested
real_id is honoured wherever it can be, an absent status defaults to
N, a merge follows STATUS_STRENGTH (INVALID never wins, the confirmed
class — MANUAL, the legacy MHK/N, the future VALID — weighs together),
generated ids carry no hyphen, and the uniqueness check runs on the
full prefixed id.

The occurrences come from a generated translation, so the tests run
without a Kleio server. Check tests/__init__.py for parameters

"""

import random as random_module
import re

import pytest

from tests import skip_on_github_actions
from tests.kleio_import_helpers import (
    import_xml,
    real_entity_of,
    source_xml,
    test_set,
)
from timelink.api.models.rentity import (
    BLink,
    Link,
    LinkStatus,
    RealEntityIdChangeError,
    RealEntityIdExists,
    REntity,
    STATUS_STRENGTH,
)

# https://docs.pytest.org/en/latest/how-to/skipping.html
pytestmark = skip_on_github_actions

MODEL_SOURCE = "ki-model"


def occurrences(database, tmp_path, n=6):
    """A source with n occurrences, imported; returns their ids"""
    ids = [f"km-p{i}" for i in range(1, n + 1)]
    path = tmp_path / "ki-model.xml"
    path.write_text(source_xml(MODEL_SOURCE, [(id_, f"Model Person {i}") for i, id_ in enumerate(ids, start=1)]))
    stats = import_xml(database, path)
    assert stats["nerrors"] == 0, stats["errors"]
    return ids


def leave_backup(database, occurrence, rid):
    """Unlink an occurrence, leaving a backup link as a reimport would"""
    with database.session() as session:
        session.query(Link).filter(Link.entity == occurrence).delete()
        session.add(
            BLink(
                rid=rid,
                entity=occurrence,
                user="user",
                rule="backup",
                status=LinkStatus.N,
            )
        )
        session.commit()


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_same_id_with_absent_status_defaults_to_n(empty_db, tmp_path):
    """same_as(x, x) without a status creates the real entity with N, not None"""
    (occ,) = occurrences(empty_db, tmp_path, 1)

    with empty_db.session() as session:
        session.expire_on_commit = False
        r = REntity.same_as(occ, occ, session=session)

        assert r.status == LinkStatus.N
        link = session.query(Link).filter(Link.entity == occ).one()
        assert link.status == LinkStatus.N


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_linking_to_a_linked_occurrence_rejects_a_different_id(empty_db, tmp_path):
    """A real_id that is not the one the occurrence already has is an error, not a crash"""
    occ1, occ2 = occurrences(empty_db, tmp_path, 2)

    with empty_db.session() as session:
        made = REntity.make_real(occ1, real_id="ra000001", session=session)

        with pytest.raises(RealEntityIdChangeError):
            REntity.same_as(occ1, occ2, real_id="ra000009", session=session)

        # and the requested id is accepted when it is the one the occurrence has
        r = REntity.same_as(occ1, occ2, real_id=made.id, session=session)
        assert r.id == made.id
        assert real_entity_of(empty_db, occ2) == made.id


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_make_real_honours_a_requested_id_over_a_backup(empty_db, tmp_path):
    """A real_id requested by the caller wins over the real entity of a backup link"""
    (occ,) = occurrences(empty_db, tmp_path, 1)

    with empty_db.session() as session:
        session.expire_on_commit = False
        previous = REntity.make_real(occ, session=session)
    leave_backup(empty_db, occ, previous.id)

    with empty_db.session() as session:
        session.expire_on_commit = False
        made = REntity.make_real(occ, real_id="rp-9", session=session)

        assert made.id == "rp-9"
        assert session.get(REntity, previous.id) is not None

    assert real_entity_of(empty_db, occ) == "rp-9"


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_make_real_recovers_when_no_id_is_requested(empty_db, tmp_path):
    """Without a requested id, the real entity of the backup link is reused"""
    (occ,) = occurrences(empty_db, tmp_path, 1)

    with empty_db.session() as session:
        session.expire_on_commit = False
        previous = REntity.make_real(occ, session=session)
    leave_backup(empty_db, occ, previous.id)

    with empty_db.session() as session:
        session.expire_on_commit = False
        made = REntity.make_real(occ, session=session)

    assert made.id == previous.id
    assert real_entity_of(empty_db, occ) == previous.id


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_make_real_rejects_a_requested_id_that_exists(empty_db, tmp_path):
    occ1, occ2 = occurrences(empty_db, tmp_path, 2)

    with empty_db.session() as session:
        REntity.make_real(occ1, real_id="ra000001", session=session)

        with pytest.raises(RealEntityIdExists):
            REntity.make_real(occ2, real_id="ra000001", session=session)


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_reuse_of_a_backup_rejects_a_different_requested_id(empty_db, tmp_path):
    """Two occurrences backed up to the same real entity cannot become a third one"""
    occ1, occ2 = occurrences(empty_db, tmp_path, 2)

    with empty_db.session() as session:
        previous = REntity.make_real(occ1, real_id="ra000001", session=session)
    leave_backup(empty_db, occ1, previous.id)
    leave_backup(empty_db, occ2, previous.id)

    with empty_db.session() as session:
        with pytest.raises(RealEntityIdChangeError):
            REntity.same_as(occ1, occ2, real_id="rb000009", session=session)

        # without the request the recovered real entity is reused
        r = REntity.same_as(occ1, occ2, session=session)
        assert r.id == previous.id
        assert real_entity_of(empty_db, occ2) == previous.id


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_invalid_never_wins_a_merge(empty_db, tmp_path):
    """A merge follows STATUS_STRENGTH, not the alphabet of the status values"""
    occ1, occ2 = occurrences(empty_db, tmp_path, 2)

    with empty_db.session() as session:
        session.expire_on_commit = False
        # under the old comparison of the raw values, INVALID ("I") beat SOURCE ("2")
        weak = REntity.make_real(occ1, real_id="ra000001", status=LinkStatus.INVALID, session=session)
        strong = REntity.make_real(occ2, real_id="ra000002", status=LinkStatus.SOURCE, session=session)
        assert STATUS_STRENGTH[weak.status] < STATUS_STRENGTH[strong.status]

        r = REntity.same_as(occ1, occ2, session=session)

    assert r.id == strong.id
    assert real_entity_of(empty_db, occ1) == strong.id


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_mhk_and_n_are_a_tie_broken_by_smaller_id(empty_db, tmp_path):
    """The two legacy statuses weigh the same; the smaller id survives a merge"""
    occ1, occ2 = occurrences(empty_db, tmp_path, 2)

    with empty_db.session() as session:
        session.expire_on_commit = False
        # under the old comparison of the raw values, N ("N") beat MHK ("MHK")
        first = REntity.make_real(occ1, real_id="ra000001", status=LinkStatus.N, session=session)
        second = REntity.make_real(occ2, real_id="ra000002", status=LinkStatus.MHK, session=session)
        assert STATUS_STRENGTH[first.status] == STATUS_STRENGTH[second.status]

        r = REntity.same_as(occ1, occ2, session=session)

    assert r.id == first.id
    assert real_entity_of(empty_db, occ2) == first.id


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_manual_and_source_follow_the_documented_order(empty_db, tmp_path):
    """MANUAL beats SOURCE and SOURCE beats AUTOMATIC, as documented"""
    occ1, occ2, occ3 = occurrences(empty_db, tmp_path, 3)

    with empty_db.session() as session:
        session.expire_on_commit = False
        manual = REntity.make_real(occ1, real_id="ra000009", status=LinkStatus.MANUAL, session=session)
        REntity.make_real(occ2, real_id="ra000001", status=LinkStatus.SOURCE, session=session)
        REntity.make_real(occ3, real_id="ra000002", status=LinkStatus.AUTOMATIC, session=session)

        r = REntity.same_as(occ1, occ2, session=session)
        assert r.id == manual.id

        r = REntity.same_as(occ2, occ3, session=session)
        assert r.id == manual.id
        assert real_entity_of(empty_db, occ3) == manual.id


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_a_merge_accepts_the_requested_survivor(empty_db, tmp_path):
    """A real_id matching one of the two merged real entities picks the survivor"""
    occ1, occ2, occ3, occ4 = occurrences(empty_db, tmp_path, 4)

    with empty_db.session() as session:
        session.expire_on_commit = False
        REntity.make_real(occ1, real_id="ra000001", session=session)
        REntity.same_as(occ2, occ1, status=LinkStatus.SOURCE, session=session)
        REntity.make_real(occ3, real_id="rb000001", session=session)
        REntity.same_as(occ4, occ3, status=LinkStatus.SOURCE, session=session)

        # both clusters weigh the same (N); the smaller id would survive,
        # but the request picks rb000001
        r = REntity.same_as(occ1, occ3, real_id="rb000001", session=session)

        assert r.id == "rb000001"
        assert real_entity_of(empty_db, occ1) == "rb000001"
        assert real_entity_of(empty_db, occ2) == "rb000001"
        assert session.get(REntity, "ra000001") is None


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_a_merge_rejects_a_requested_id_of_a_third_entity(empty_db, tmp_path):
    occ1, occ2, occ3 = occurrences(empty_db, tmp_path, 3)

    with empty_db.session() as session:
        REntity.make_real(occ1, real_id="ra000001", session=session)
        REntity.make_real(occ2, real_id="ra000002", session=session)

        with pytest.raises(RealEntityIdChangeError):
            REntity.same_as(occ1, occ2, real_id="rc000009", session=session)

        # nothing was merged
        assert real_entity_of(empty_db, occ1) == "ra000001"
        assert real_entity_of(empty_db, occ2) == "ra000002"
        assert real_entity_of(empty_db, occ3) is None


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_generated_ids_have_no_hyphen(empty_db, tmp_path):
    (occ,) = occurrences(empty_db, tmp_path, 1)

    with empty_db.session() as session:
        made = REntity.make_real(occ, real_id_prefix="rp", session=session)

    assert re.fullmatch(r"rp\d{6}", made.id), made.id


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_generate_id_probes_the_full_prefixed_id(empty_db, tmp_path, monkeypatch):
    """A number whose prefixed form already exists is not proposed again"""
    (occ,) = occurrences(empty_db, tmp_path, 1)

    with empty_db.session() as session:
        session.add(REntity(id="rp000000", user="user", description="taken", status=LinkStatus.N))
        session.commit()

        # six draws of 0 propose rp000000, which exists; six draws of 3 propose
        # rp333333, which does not. generate_id must skip the first candidate
        draws = [0.05] * 6 + [0.35] * 6
        monkeypatch.setattr(random_module, "random", iter(draws).__next__)

        candidate = REntity.generate_id(real_id_prefix="rp", session=session)

    assert candidate == "rp333333"
