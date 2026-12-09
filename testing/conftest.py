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
