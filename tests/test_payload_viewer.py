"""The dev-only viewer."""

import sys

import pytest

from app.dev import payload_viewer


@pytest.fixture
def document(tmp_path, monkeypatch):
    path = tmp_path / "letter.txt"
    path.write_text("Nadia Voss paid $620.\n\nMs. Voss left.", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["payload_viewer", str(path)])


@pytest.mark.parametrize("value", [None, "", "prod", "DEV"])
def test_refuses_unless_app_env_is_dev(document, monkeypatch, capsys, value):
    monkeypatch.delenv("APP_ENV", raising=False)
    if value is not None:
        monkeypatch.setenv("APP_ENV", value)
    with pytest.raises(SystemExit, match="Refusing to run"):
        payload_viewer.main()
    assert capsys.readouterr().out == ""


def test_shows_both_sides_and_token_counts(document, monkeypatch, capsys):
    monkeypatch.setenv("APP_ENV", "dev")
    payload_viewer.main()
    out = capsys.readouterr().out
    assert "Nadia Voss paid $620." in out and "[CLIENT_1] paid [AMOUNT_1]." in out
    assert "CLIENT   1 different, used 2 times" in out
    assert '"text": "[CLIENT_1] paid [AMOUNT_1].\\n\\nMs. [CLIENT_1] left."' in out
