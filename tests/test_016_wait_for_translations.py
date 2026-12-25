"""Tests for TimelinkDatabase._wait_for_translations.

Exercises the retry / terminal-error / timeout behavior with a fake kleio
server that walks scripted status sequences — no real Kleio server needed.
time.sleep is patched out so polls run back-to-back.

Observed failure mode these tests lock in (kleio-server 12.9.588): a failed
translation reverts the file to status "T" instead of a terminal state
(trace: T -> P -> T -> P -> E), which the old P/Q-only wait loop turned
into a silent skip. See issue #96.

A second one: a request that starts no job at all, seen for a file asked
for right after a long batch. Those tests give the wait a clock of its own,
which only advances when it sleeps, so that the timeout elapses at once.
"""

import logging
from types import SimpleNamespace

import pytest

from timelink.api import database_kleio
from timelink.api.database import TimelinkDatabase
from timelink.kleio import import_status_enum


class FakeKleioFile:
    def __init__(self, path, status):
        self.path = path
        self.status = SimpleNamespace(value=status)


class ScriptedKleioServer:
    """Fake kleio server returning scripted translation statuses.

    script: {path: [status, ...]} — each get_translations() call returns the
    head of the list and advances it; the last status sticks once reached.
    retry_script: {path: [status, ...]} — installed when translate() is
    called for that path, modelling the server's behavior on a retry.
    """

    def __init__(self, script, retry_script=None):
        self._seq = {p: list(seq) for p, seq in script.items()}
        self._retry_script = retry_script or {}
        self.translate_calls = []

    def get_translations(self, path="", recurse=True, status=None):
        files = []
        for p, seq in self._seq.items():
            files.append(FakeKleioFile(p, seq[0]))
            if len(seq) > 1:
                seq.pop(0)
        return files

    def translate(self, path, recurse="no", spawn="no"):
        self.translate_calls.append(path)
        if path in self._retry_script:
            self._seq[path] = list(self._retry_script[path])


@pytest.fixture
def db(tmp_path):
    return TimelinkDatabase(db_url=f"sqlite:///{tmp_path}/wait_test.db")


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr("timelink.api.database_kleio.time.sleep", lambda *_: None)


def warnings_and_errors(caplog):
    return [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_all_reach_terminal_status(db, caplog):
    """Files that translate cleanly just finish; no retry, no warnings."""
    db.kserver = ScriptedKleioServer({"a.cli": ["T", "P", "V"], "b.cli": ["Q", "P", "W"]})
    db._wait_for_translations(["a.cli", "b.cli"])
    assert db.kserver.translate_calls == []
    assert warnings_and_errors(caplog) == []


def test_failed_translation_is_retried_once(db, caplog):
    """A revert from P back to T means the translation failed: retry once,
    then accept the terminal status (here E, as the server does on retry)."""
    db.kserver = ScriptedKleioServer(
        {"good.cli": ["P", "V"], "bad.cli": ["T", "P", "T"]},
        retry_script={"bad.cli": ["P", "E"]},
    )
    db._wait_for_translations(["good.cli", "bad.cli"])
    assert db.kserver.translate_calls == ["bad.cli"]
    messages = [r.getMessage() for r in warnings_and_errors(caplog)]
    assert any("bad.cli failed; retrying" in m for m in messages)
    assert any("bad.cli finished with errors" in m for m in messages)


def test_second_failure_gives_up_with_error(db, caplog):
    """A file that reverts to T again after the retry is reported and
    dropped from the pending set — not silently skipped, not retried twice."""
    db.kserver = ScriptedKleioServer(
        {"bad.cli": ["P", "T"]},
        retry_script={"bad.cli": ["P", "T"]},
    )
    db._wait_for_translations(["bad.cli"])
    assert db.kserver.translate_calls == ["bad.cli"]
    messages = [r.getMessage() for r in warnings_and_errors(caplog)]
    assert any("bad.cli failed; retrying" in m for m in messages)
    assert any("bad.cli failed twice" in m for m in messages)


def test_translation_errors_accepted_when_requested(db, caplog):
    """With with_translation_errors=True an E status is terminal but not an
    error (the caller will import the file anyway)."""
    db.kserver = ScriptedKleioServer({"e.cli": ["P", "E"]})
    db._wait_for_translations(["e.cli"], with_translation_errors=True)
    assert db.kserver.translate_calls == []
    assert warnings_and_errors(caplog) == []


def test_timeout_reports_unfinished_files(db, caplog):
    """Files that never reach a terminal status (stuck in T, or absent from
    the listing because the job was never registered) are reported."""
    db.kserver = ScriptedKleioServer({"stuck.cli": ["T"]})
    db._wait_for_translations(["stuck.cli", "ghost.cli"], max_wait=0)
    assert db.kserver.translate_calls == []
    messages = [r.getMessage() for r in warnings_and_errors(caplog)]
    assert any("stuck.cli did not complete" in m for m in messages)
    assert any("ghost.cli did not complete" in m for m in messages)


class Clock:
    """time as the wait sees it: it advances only when the wait sleeps"""

    def __init__(self):
        self.now = 1_000.0

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


@pytest.fixture
def clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr("timelink.api.database_kleio.time", clock)
    return clock


def test_translation_that_did_not_start_is_requested_again(db, caplog, clock):
    """A file that stays "needs translation" while nothing is in progress is asked for again

    Seen for a file requested right after a long batch (migration of an MHK
    home, kleio-server 12.9.588): the request started no job, the wait ran to
    its timeout, and the file was not imported; asking again translated it in
    seconds.
    """
    db.kserver = ScriptedKleioServer({"late.cli": ["T"]}, retry_script={"late.cli": ["V"]})
    started = clock.time()

    db._wait_for_translations(["late.cli"])

    assert db.kserver.translate_calls == ["late.cli"]
    # asked again when the timeout elapses, seen translated on the next poll
    assert clock.time() - started == pytest.approx(database_kleio.TRANSLATION_START_TIMEOUT + 1)
    assert any("late.cli did not start" in r.getMessage() for r in warnings_and_errors(caplog))


def test_a_translation_in_progress_is_not_requested_again(db, caplog, clock):
    """A file that is translating is left alone, however long it takes"""
    db.kserver = ScriptedKleioServer({"slow.cli": ["P"] * 40 + ["V"]})

    db._wait_for_translations(["slow.cli"])

    assert db.kserver.translate_calls == []
    assert warnings_and_errors(caplog) == []


def test_a_file_waiting_its_turn_is_not_requested_again(db, caplog, clock):
    """While a file of the batch is translating, those not started yet are left alone

    The server takes a batch one file at a time; their turn is coming.
    """
    polls = 40
    db.kserver = ScriptedKleioServer(
        {"long.cli": ["P"] * polls + ["V"], "queued.cli": ["T"] * polls + ["V"]},
        retry_script={"queued.cli": ["E"]},
    )

    db._wait_for_translations(["long.cli", "queued.cli"])

    assert db.kserver.translate_calls == []
    assert warnings_and_errors(caplog) == []


def test_a_translation_that_never_starts_is_requested_again_only_once(db, caplog, clock):
    """The second request is the last: the wait then ends at its timeout, saying so"""
    db.kserver = ScriptedKleioServer({"never.cli": ["T"]})
    started = clock.time()

    db._wait_for_translations(["never.cli"], max_wait=120)

    assert db.kserver.translate_calls == ["never.cli"]
    assert clock.time() - started == pytest.approx(120)
    assert any("never.cli did not complete within 120s" in r.getMessage() for r in warnings_and_errors(caplog))


def test_a_batch_the_server_picks_up_late_is_not_asked_for_twice(db, caplog, clock):
    """Nothing in progress for a while after a batch was asked for is not a lost request

    The migration of an MHK home asked for 178 files; fifteen seconds on the
    server had picked up none, and the wait asked for all of them again: the
    batch was translated twice, and most of it was still untranslated when
    the ten minutes were over.
    """
    late = database_kleio.TRANSLATION_START_TIMEOUT // 2  # polls before the server starts on the batch
    script = {f"{name}.cli": ["T"] * late + ["P", "V"] for name in ("a", "b", "c")}
    db.kserver = ScriptedKleioServer(script)

    db._wait_for_translations(list(script))

    assert db.kserver.translate_calls == []
    assert warnings_and_errors(caplog) == []


def test_a_request_that_started_nothing_is_asked_for_again_once_the_rest_is_done(db, caplog, clock):
    """A file left aside when the rest of the batch is done is asked for once the server is quiet"""
    polls = database_kleio.TRANSLATION_START_TIMEOUT + 20
    db.kserver = ScriptedKleioServer(
        {"long.cli": ["P"] * polls + ["V"], "lost.cli": ["T"]},
        retry_script={"lost.cli": ["P", "V"]},
    )

    db._wait_for_translations(["long.cli", "lost.cli"])

    assert db.kserver.translate_calls == ["lost.cli"]
    assert any("lost.cli did not start" in r.getMessage() for r in warnings_and_errors(caplog))
    assert not [r for r in warnings_and_errors(caplog) if "did not complete" in r.getMessage()]


def test_with_no_limit_the_wait_lasts_while_translations_keep_finishing(db, caplog, clock):
    """Without a maximum, a batch still finishing long after the usual ten minutes is waited for"""
    script = {
        "a.cli": ["P"] * 700 + ["V"],
        "b.cli": ["T"] * 300 + ["P"] * 400 + ["V"],
        "c.cli": ["T"] * 700 + ["P"] + ["V"],
    }
    db.kserver = ScriptedKleioServer(script)

    db._wait_for_translations(list(script), max_wait=None)

    assert warnings_and_errors(caplog) == []


def test_with_no_limit_the_wait_ends_when_nothing_changes(db, caplog, clock):
    """Without a maximum, a server that stops producing ends the wait, saying so"""
    db.kserver = ScriptedKleioServer({"stuck.cli": ["T"]})
    started = clock.time()

    db._wait_for_translations(["stuck.cli"], max_wait=None)

    assert db.kserver.translate_calls == ["stuck.cli"], "asked for again once"
    assert clock.time() - started == pytest.approx(
        database_kleio.TRANSLATION_START_TIMEOUT + database_kleio.NO_PROGRESS_TIMEOUT
    )
    assert any("stuck.cli did not complete: nothing changed for" in r.getMessage() for r in warnings_and_errors(caplog))


# ------------------------------------------------------------ update_from_sources


class ListedFile:
    """A Kleio file as the server lists it, with the import status the database gives it"""

    def __init__(self, path, status, import_status):
        self.path = path
        self.status = SimpleNamespace(value=status)
        self.import_status = import_status_enum(import_status)


class ListingServer:
    """A Kleio server that lists files; asked to translate, it records that"""

    def __init__(self, files):
        self.files = files
        self.translate_calls = []

    def get_translations(self, path="", recurse=True, status=None):
        if status is None:
            return list(self.files)
        return [kfile for kfile in self.files if kfile.status.value == status]

    def translate(self, path, recurse="no", spawn="no"):
        self.translate_calls.append(path)


def _need(files, with_import_errors=False, with_import_warnings=False, match_path=False):
    """get_need_import as the database decides it, on the import statuses the files were given"""
    wanted = {"N", "U"}
    wanted |= {"E"} if with_import_errors else set()
    wanted |= {"W"} if with_import_warnings else set()
    return [kfile for kfile in files if kfile.import_status.value in wanted]


@pytest.fixture()
def imports(monkeypatch):
    """What update_from_sources would import: the import itself is replaced"""
    outcome = {"requested": [], "raises": {}}

    def fake_import(spec, session, options):
        outcome["requested"].append(spec)
        if spec in outcome["raises"]:
            raise outcome["raises"][spec]

    monkeypatch.setattr(database_kleio, "translation_location", lambda kfile, kserver: (kfile.path, {}))
    monkeypatch.setattr(database_kleio, "import_from_xml", fake_import)
    return outcome


def test_update_from_sources_gives_the_wait_its_limit_and_can_leave_changed_files_alone(db, monkeypatch, imports):
    """A long wait can be asked for; files changed since their import can be left alone"""
    files = [
        ListedFile("new.cli", "V", "N"),
        ListedFile("changed.cli", "V", "U"),
        ListedFile("errored.cli", "V", "E"),
        ListedFile("todo.cli", "T", "N"),
    ]
    db.kserver = ListingServer(files)
    waits = []
    monkeypatch.setattr(db, "get_need_import", _need)
    monkeypatch.setattr(db, "_wait_for_translations", lambda paths, **options: waits.append(options["max_wait"]))

    outcome = db.update_from_sources("sources", with_import_errors=True, max_wait=None, skip_updated=True)

    assert waits == [None], "the limit given is the limit the wait gets"
    assert db.kserver.translate_calls == ["todo.cli"]
    assert imports["requested"] == [
        "new.cli",
        "errored.cli",
    ], "never imported, and imported with errors; not the changed one"
    assert outcome["imported"] == ["new.cli", "errored.cli"] and outcome["failed"] == []

    monkeypatch.setattr(db, "_wait_for_translations", lambda paths, **options: waits.append(options["max_wait"]))

    db.update_from_sources("sources", with_import_errors=True)

    assert waits[-1] == 600, "the usual ten minutes when nothing is said"
    assert imports["requested"][2:] == ["new.cli", "changed.cli", "errored.cli"], "a changed file is imported again"


def test_an_import_that_raises_is_reported_not_only_logged(db, monkeypatch, imports, caplog):
    """A file whose import raised is among the failed, with the exception

    A source of an MHK home had a date that is no date; its import raised, the
    log said so, and the migration reported it as "not imported" and nothing more.
    """
    files = [ListedFile("good.cli", "V", "N"), ListedFile("bad.cli", "V", "N")]
    db.kserver = ListingServer(files)
    monkeypatch.setattr(db, "get_need_import", _need)
    imports["raises"]["bad.cli"] = ValueError("invalid literal for int() with base 10: 'dia'")

    outcome = db.update_from_sources("sources")

    assert outcome == {
        "imported": ["good.cli"],
        "failed": [{"path": "bad.cli", "error": "ValueError: invalid literal for int() with base 10: 'dia'"}],
    }
    assert any("invalid literal" in r.getMessage() for r in caplog.records), "the log keeps saying it too"
