"""Tests for parameters sent by KleioServer.translate."""

import pytest

from timelink.kleio.kleio_server import KleioServer


@pytest.fixture
def kserver() -> KleioServer:
    return KleioServer(url="http://localhost:1", token="t", kleio_home=".")


def test_translate_passes_structure_to_rpc(kserver: KleioServer, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict[str, str]]] = []

    def fake_call(method: str, params: dict[str, str], token: str | None = None) -> dict[str, bool]:
        calls.append((method, params))
        return {"queued": True}

    monkeypatch.setattr(kserver, "call", fake_call)

    result = kserver.translate(
        "projects/test-project/sources/example.cli",
        recurse="no",
        spawn="no",
        structure="projects/test-project/structures/custom.str",
    )

    assert calls == [
        (
            "translations_translate",
            {
                "path": "projects/test-project/sources/example.cli",
                "recurse": "no",
                "spawn": "no",
                "structure": "projects/test-project/structures/custom.str",
            },
        )
    ]
    assert result == ({"queued": True}, None)


def test_translate_omits_structure_when_not_given(kserver: KleioServer, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict[str, str]]] = []

    def fake_call(method: str, params: dict[str, str], token: str | None = None) -> dict[str, bool]:
        calls.append((method, params))
        return {"queued": True}

    monkeypatch.setattr(kserver, "call", fake_call)

    kserver.translate("projects/test-project/sources/example.cli", recurse="no", spawn="no")

    assert calls == [
        (
            "translations_translate",
            {
                "path": "projects/test-project/sources/example.cli",
                "recurse": "no",
                "spawn": "no",
            },
        )
    ]


def test_translate_preserves_token_as_fourth_positional_argument(
    kserver: KleioServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, dict[str, str]]] = []

    def fake_call(method: str, params: dict[str, str], token: str | None = None) -> dict[str, bool]:
        calls.append((method, params))
        return {"queued": True}

    monkeypatch.setattr(kserver, "call", fake_call)

    result = kserver.translate("projects/test-project/sources/example.cli", "no", "no", "user-token")

    assert calls == [
        (
            "translations_translate",
            {
                "path": "projects/test-project/sources/example.cli",
                "recurse": "no",
                "spawn": "no",
            },
        )
    ]
    assert result == ({"queued": True}, "user-token")
