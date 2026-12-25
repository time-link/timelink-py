"""Where the import reads a translation from.

The Kleio server serves its exports by file name over http, and a name with
an accented letter in decomposed form, as macOS writes it, comes back as an
empty document. The translation file on this machine is fine, so the import
reads it there when the Kleio home is on this machine.

"""

from pathlib import Path
from types import SimpleNamespace

from timelink.api.database_utils import translation_location

#: "Sé" as macOS stores it: e followed by a combining acute accent
DECOMPOSED = "Se\u0301"


def server_at(home):
    return SimpleNamespace(
        get_kleio_home=lambda: str(home) if home else home,
        get_url=lambda: "http://127.0.0.1:8088",
        get_token=lambda: "a-secret",
    )


def listed(path: str, xml_url: str):
    """A Kleio file as the server lists it: the two fields the location needs"""
    return SimpleNamespace(path=path, xml_url=xml_url)


def test_the_file_on_this_machine_is_read_when_the_home_is_here(tmp_path):
    home = tmp_path / "home"
    translation = home / "sources" / f"Doc 4 {DECOMPOSED}.xml"
    translation.parent.mkdir(parents=True)
    translation.write_text("<KLEIO/>", encoding="utf-8")
    kfile = listed(f"sources/Doc 4 {DECOMPOSED}.cli", "/rest/exports/sources/Doc%204%20Se%CC%81.xml")

    spec, options = translation_location(kfile, server_at(home))

    assert spec == str(translation)
    assert options == {}, "no server is needed to read a local file"


def test_the_server_is_asked_when_the_home_is_elsewhere(tmp_path):
    """A server on another machine: the file is fetched from it, with its url and token"""
    kfile = listed("sources/plain.cli", "/rest/exports/sources/plain.xml")

    spec, options = translation_location(kfile, server_at(tmp_path / "elsewhere"))

    assert spec == "/rest/exports/sources/plain.xml"
    assert options == {"kleio_url": "http://127.0.0.1:8088", "kleio_token": "a-secret"}


def test_the_server_is_asked_when_the_translation_is_not_here(tmp_path):
    """Listed by the server but not on this disk: fetched from the server"""
    kfile = listed("sources/gone.cli", "/rest/exports/sources/gone.xml")

    spec, options = translation_location(kfile, server_at(tmp_path))

    assert spec == "/rest/exports/sources/gone.xml"
    assert "kleio_token" in options


def test_a_home_given_relative_to_the_working_directory(tmp_path, monkeypatch):
    """``KleioServer.attach`` knows no better than the working directory: the file is looked up there"""
    monkeypatch.chdir(tmp_path)
    Path("sources").mkdir()
    Path("sources", "x.xml").write_text("<KLEIO/>", encoding="utf-8")

    spec, options = translation_location(listed("sources/x.cli", "/rest/exports/sources/x.xml"), server_at("."))

    assert (spec, options) == (str(Path("sources/x.xml")), {})
