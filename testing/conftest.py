import pytest


@pytest.fixture(autouse=True)
def _isolate_printer_incident_log(monkeypatch, tmp_path):
    """Keep tests from writing fake incidents into the real printer-incidents.log."""
    monkeypatch.setenv("PC1_PRINTER_INCIDENT_LOG", str(tmp_path / "printer-incidents.log"))


@pytest.fixture(autouse=True)
def _isolate_last_good(monkeypatch, tmp_path):
    """Keep tests from reading or writing the real last-good results."""
    import app.last_good

    monkeypatch.setattr(app.last_good, "LAST_GOOD_DIR", tmp_path / "last_good")


@pytest.fixture(autouse=True)
def _isolate_config_file(monkeypatch, tmp_path):
    """Settings endpoints save before they answer; keep those saves off the real config.json."""
    import app.config
    import app.main

    def save_to_tmp(new_settings):
        (tmp_path / "config.json").write_text(new_settings.model_dump_json())

    monkeypatch.setattr(app.main, "save_config", save_to_tmp)
    monkeypatch.setattr(app.main, "load_config", lambda: app.config.Settings())
