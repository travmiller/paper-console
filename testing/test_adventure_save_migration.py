"""Adventure saves still inside app/ move out before an update can replace app/."""

import json

from app.modules import adventure


def test_legacy_saves_move_to_the_project_root(monkeypatch, tmp_path):
    legacy = tmp_path / "app" / "data" / "adventure_saves"
    root = tmp_path / "adventure_saves"
    legacy.mkdir(parents=True)
    root.mkdir()
    monkeypatch.setattr(adventure, "LEGACY_SAVES_DIR", legacy)
    monkeypatch.setattr(adventure, "SAVES_DIR", root)

    (legacy / "old-game.json").write_text(json.dumps({"active_story": "x"}))
    (legacy / "both.json").write_text(json.dumps({"active_story": "older"}))
    (root / "both.json").write_text(json.dumps({"active_story": "newer"}))

    adventure.migrate_legacy_saves()

    assert json.loads((root / "old-game.json").read_text()) == {"active_story": "x"}
    # A newer save already at the root is kept.
    assert json.loads((root / "both.json").read_text()) == {"active_story": "newer"}


def test_no_legacy_folder_is_fine(monkeypatch, tmp_path):
    monkeypatch.setattr(adventure, "LEGACY_SAVES_DIR", tmp_path / "missing")
    monkeypatch.setattr(adventure, "SAVES_DIR", tmp_path / "adventure_saves")
    adventure.migrate_legacy_saves()


def test_a_save_that_cant_be_moved_is_reported_and_kept(monkeypatch, tmp_path):
    legacy = tmp_path / "legacy"
    legacy.mkdir()
    (legacy / "game.json").write_text("{}")
    monkeypatch.setattr(adventure, "LEGACY_SAVES_DIR", legacy)
    monkeypatch.setattr(adventure, "SAVES_DIR", tmp_path / "adventure_saves")

    def broken_copy(*_args, **_kwargs):
        raise OSError("read-only")

    monkeypatch.setattr(adventure.shutil, "copy2", broken_copy)

    assert adventure.migrate_legacy_saves() is False
    assert (legacy / "game.json").exists()
