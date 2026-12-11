"""Loading config.json when it is unreadable: never lose the good backup."""

import json
import os

import app.config as config


def _point_config_at(monkeypatch, tmp_path):
    # load_config finds files next to the app package; aim it at tmp_path instead.
    real_join = os.path.join
    base = config.os.path.dirname(config.os.path.dirname(config.os.path.abspath(config.__file__)))

    def join(first, *rest):
        if first == base:
            return real_join(str(tmp_path), *rest)
        return real_join(first, *rest)

    monkeypatch.setattr(config.os.path, "join", join)


def test_a_good_backup_survives_an_unreadable_config(monkeypatch, tmp_path):
    _point_config_at(monkeypatch, tmp_path)
    good = config.Settings(city_name="Testville").model_dump(mode="json")
    (tmp_path / "config.json").write_text("{ not json")
    (tmp_path / "config.json.bak").write_text(json.dumps(good))

    loaded = config.load_config()

    assert loaded.city_name == "Testville"
    # The backup is still the good file, and config.json was restored from it.
    assert json.loads((tmp_path / "config.json.bak").read_text())["city_name"] == "Testville"
    assert json.loads((tmp_path / "config.json").read_text())["city_name"] == "Testville"
    # The unreadable file is kept for recovery by hand.
    assert (tmp_path / "config.json.corrupt").read_text() == "{ not json"

    # A later save still rotates a good file into the backup.
    config.save_config(loaded)
    assert json.loads((tmp_path / "config.json.bak").read_text())["city_name"] == "Testville"


def test_first_boot_uses_defaults_without_a_corrupt_copy(monkeypatch, tmp_path):
    _point_config_at(monkeypatch, tmp_path)

    loaded = config.load_config()

    assert loaded.city_name == config.Settings().city_name
    assert not (tmp_path / "config.json.corrupt").exists()
