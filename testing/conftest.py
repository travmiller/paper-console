import pytest


@pytest.fixture(autouse=True)
def _isolate_printer_incident_log(monkeypatch, tmp_path):
    """Keep tests from writing fake incidents into the real printer-incidents.log."""
    monkeypatch.setenv("PC1_PRINTER_INCIDENT_LOG", str(tmp_path / "printer-incidents.log"))
