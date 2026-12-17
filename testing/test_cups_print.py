import asyncio
import io
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError
from xml.etree import ElementTree

import pytest
from fastapi import BackgroundTasks, HTTPException
from PIL import Image
from starlette.requests import Request

from app.config import CupsPrinterConfig, PRINTER_WIDTH, Settings
import app.config as config_module
import app.main as main_module
from app import cups_printing
from scripts.cups import pc1_cups
from testing.render_all_prints import CapturePrinter


def test_avahi_service_template_is_valid_and_advertises_pdf_and_urf():
    helper_path = Path(__file__).resolve().parents[1] / "scripts/cups/pc1-cups-admin"
    helper = helper_path.read_text(encoding="utf-8")
    match = re.search(
        r'cat > "\$AVAHI_SERVICE_TEMP" <<EOL\n(.*?)\nEOL',
        helper,
        re.DOTALL,
    )
    assert match

    xml = match.group(1).replace("$printer_uuid", "12345678-1234-4234-8234-123456789abc")
    root = ElementTree.fromstring(xml)
    service = root.find("service")
    assert service is not None
    assert service.findtext("type") == "_ipp._tcp"
    assert service.findtext("subtype") == "_universal._sub._ipp._tcp"
    records = [record.text for record in service.findall("txt-record")]
    assert len(records) == len(set(records))
    assert "pdl=application/pdf,image/urf" in records
    assert "URF=V1.4,CP1,W8,PQ4,RS300,FN3" in records


def test_cups_helper_opens_tcp_listener_before_advertising_queue():
    helper_path = Path(__file__).resolve().parents[1] / "scripts/cups/pc1-cups-admin"
    helper = helper_path.read_text(encoding="utf-8")
    match = re.search(
        r'cat > "\$CUPS_SOCKET_DROPIN_TEMP" <<EOL\n(.*?)\nEOL',
        helper,
        re.DOTALL,
    )

    assert match
    assert match.group(1) == "[Socket]\nListenStream=631"
    assert "systemctl enable --now cups.socket" in helper
    assert 'ss -H -ltn "sport = :631" | grep -q .' in helper
    enabled_branch = helper.split('if [ "$STATE" = "enabled" ]; then', 1)[1]
    enabled_branch = enabled_branch.split("\nsystemctl start cups.service", 1)[0]
    disabled_branch = helper.split("\nsystemctl start cups.service", 1)[1]
    assert enabled_branch.index("install_cups_network_listener") < enabled_branch.index(
        "install_plain_ipp_service"
    )
    assert disabled_branch.index("remove_cups_network_listener") < disabled_branch.index(
        "systemctl disable --now cups.socket"
    )


def test_disabling_network_printing_preserves_the_cups_queue_uuid():
    helper_path = Path(__file__).resolve().parents[1] / "scripts/cups/pc1-cups-admin"
    helper = helper_path.read_text(encoding="utf-8")
    disabled_branch = helper.split("\nsystemctl start cups.service", 1)[1]

    assert "lpadmin -x PaperConsole" not in disabled_branch


def test_cups_helper_waits_for_queue_config_after_lpadmin(tmp_path):
    helper_path = Path(__file__).resolve().parents[1] / "scripts/cups/pc1-cups-admin"
    helper = helper_path.read_text(encoding="utf-8")
    match = re.search(
        r'printer_uuid=\$\(python3 - <<\'PY\'\n(.*?)\nPY\n\)',
        helper,
        re.DOTALL,
    )

    assert match
    printers_path = tmp_path / "printers.conf"
    script = match.group(1).replace(
        'Path("/etc/cups/printers.conf")',
        f"Path({str(printers_path)!r})",
    )
    process = subprocess.Popen(
        [sys.executable, "-c", script],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    time.sleep(0.2)
    printers_path.write_text(
        "<Printer PaperConsole>\n"
        "UUID urn:uuid:12345678-1234-4234-8234-123456789abc\n"
        "</Printer>\n",
        encoding="utf-8",
    )
    stdout, stderr = process.communicate(timeout=3)

    assert process.returncode == 0, stderr
    assert stdout.strip() == "12345678-1234-4234-8234-123456789abc"


def test_cups_ppd_uses_letter_media_and_accepts_pdf_and_urf():
    ppd_path = Path(__file__).resolve().parents[1] / "scripts/cups/paper-console.ppd"
    contents = ppd_path.read_text(encoding="utf-8")

    assert "*DefaultPageSize: Letter" in contents
    assert '*PaperDimension Letter: "612 792"' in contents
    assert '*ImageableArea Letter: "18 18 594 774"' in contents
    filters = [
        line for line in contents.splitlines() if line.startswith("*cupsFilter2:")
    ]
    assert filters == [
        '*cupsFilter2: "application/pdf printer/pc1 0 pc1-pdf-to-markdown"',
        '*cupsFilter2: "image/urf printer/pc1 0 pc1-pdf-to-markdown"',
    ]


def test_cups_filter_launcher_uses_the_project_virtual_environment():
    launcher = Path(__file__).resolve().parents[1] / "scripts/cups/pc1-pdf-to-markdown"
    contents = launcher.read_text(encoding="utf-8")

    assert 'PYTHON="$PROJECT_ROOT/.venv/bin/python"' in contents
    assert 'pc1_cups.py" --filter "$@"' in contents


def test_pi_setup_grants_cups_search_access_to_project_home():
    setup_script = Path(__file__).resolve().parents[1] / "scripts/setup_pi.sh"
    contents = setup_script.read_text(encoding="utf-8")

    assert "tesseract-ocr acl" in contents
    assert "poppler-utils" not in contents
    assert 'setfacl -m u:lp:--x "$USER_HOME"' in contents


def test_filter_launcher_mode_dispatches_filter_arguments(monkeypatch):
    observed = []
    monkeypatch.setattr(
        pc1_cups.sys,
        "argv",
        ["pc1_cups.py", "--filter", "42", "sean", "Receipt"],
    )
    monkeypatch.setattr(
        pc1_cups,
        "run_filter",
        lambda arguments: observed.append(arguments) or 0,
    )

    assert pc1_cups.main() == 0
    assert observed == [["42", "sean", "Receipt"]]


@pytest.mark.parametrize(
    ("image_format", "content_type"),
    [("PNG", "image/png"), ("JPEG", "image/jpeg")],
)
def test_filter_passes_raw_images_unchanged_to_backend(
    image_format, content_type, monkeypatch
):
    image = _image_bytes(image_format)
    output = io.BytesIO()
    monkeypatch.setattr(
        pc1_cups,
        "_load_filter_settings",
        lambda: {"max_pdf_pages": 10},
    )
    monkeypatch.setattr(pc1_cups, "_read_cups_input", lambda _filename: image)
    monkeypatch.setattr(
        pc1_cups.sys,
        "stdout",
        SimpleNamespace(buffer=output),
    )

    assert pc1_cups.run_filter(["42", "sean", "Image", "1", ""]) == 0
    assert pc1_cups._raw_image_content_type(output.getvalue()) == content_type
    assert output.getvalue() == image


def test_filter_rejects_raw_images_over_the_image_limit(monkeypatch, capsys):
    monkeypatch.setattr(pc1_cups, "MAX_IMAGE_BYTES", 8)
    monkeypatch.setattr(
        pc1_cups,
        "_load_filter_settings",
        lambda: {"max_pdf_pages": 10},
    )
    monkeypatch.setattr(
        pc1_cups,
        "_read_cups_input",
        lambda _filename: pc1_cups.PNG_SIGNATURE + b"too large",
    )

    assert pc1_cups.run_filter(["42", "sean", "Image", "1", ""]) == 1
    assert "Image is too large to print." in capsys.readouterr().err


def _write_runtime_settings(tmp_path, monkeypatch, *, enabled=True, token="t" * 43, max_pages=10):
    project_root = tmp_path / "paper-console"
    project_root.mkdir()
    (project_root / "config.json").write_text(
        json.dumps(
            {
                "cups_printer": {
                    "enabled": enabled,
                    "token": token,
                    "max_pdf_pages": max_pages,
                }
            }
        ),
        encoding="utf-8",
    )
    project_root_path = tmp_path / "project-root"
    project_root_path.write_text(str(project_root), encoding="utf-8")
    monkeypatch.setattr(pc1_cups, "CUPS_PROJECT_ROOT_PATH", project_root_path)
    return project_root


def _make_request(body, *, content_type="text/markdown", token=None):
    headers = [(b"content-type", content_type.encode("latin-1"))]
    if token is not None:
        headers.append((b"authorization", f"Bearer {token}".encode("latin-1")))
    sent = False

    async def receive():
        nonlocal sent
        if sent:
            return {"type": "http.request", "body": b"", "more_body": False}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(
        {
            "type": "http",
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/api/printer/cups",
            "raw_path": b"/api/printer/cups",
            "query_string": b"",
            "headers": headers,
            "client": ("127.0.0.1", 1234),
            "server": ("testserver", 80),
        },
        receive,
    )


def _image_bytes(image_format, *, width=800, height=400):
    image = Image.new("RGB", (width, height), "black")
    output = io.BytesIO()
    image.save(output, format=image_format)
    return output.getvalue()


class _FakePdfPage:
    def __init__(self, text="", *, has_image=False, ocr_text=""):
        self.text = text
        self.has_image = has_image
        self.ocr_text = ocr_text
        self.ocr_calls = []

    def get_text(self, _kind, *, textpage=None, sort=False):
        if textpage is not None:
            return textpage
        return self.text

    def get_images(self, *, full=False):
        return [object()] if self.has_image else []

    def get_textpage_ocr(self, **kwargs):
        self.ocr_calls.append(kwargs)
        return self.ocr_text


class _FakePdfDocument:
    def __init__(self, pages, markdown="", metadata=None):
        self.pages = pages
        self.page_count = len(pages)
        self.markdown = markdown
        self.metadata = metadata or {}
        self.markdown_calls = []
        self.closed = False

    def __iter__(self):
        return iter(self.pages)

    def load_page(self, index):
        return self.pages[index]

    def to_markdown(self, **kwargs):
        self.markdown_calls.append(kwargs)
        return self.markdown

    def close(self):
        self.closed = True


def _install_fake_pymupdf(monkeypatch, document):
    opened = []

    def open_pdf(*args, **kwargs):
        opened.append((args, kwargs))
        return document

    monkeypatch.setitem(
        sys.modules,
        "pymupdf",
        SimpleNamespace(open=open_pdf),
    )
    return opened


def test_plain_text_is_wrapped_and_escaped_as_markdown():
    result = pc1_cups.document_to_markdown(
        b"# not a heading\n![not an image](https://example.com/image.png)\n- not a list",
        "Report: Q1",
    ).decode()

    assert result == (
        "# Report: Q1\n\n"
        "\\# not a heading\n"
        "\\!\\[not an image\\]\\(https://example\\.com/image\\.png\\)\n"
        "\\- not a list\n"
    )


def test_pdf_text_is_extracted_and_page_breaks_become_paragraph_breaks(monkeypatch):
    document = _FakePdfDocument(
        [_FakePdfPage("First page"), _FakePdfPage("Second page")]
    )
    opened = _install_fake_pymupdf(monkeypatch, document)

    result = pc1_cups.pdf_to_markdown(b"%PDF-1.7 fake", "Manual").decode()

    assert result == "# Manual\n\nFirst page\n\nSecond page\n"
    assert opened == [
        ((), {"stream": b"%PDF-1.7 fake", "filetype": "pdf"})
    ]
    assert document.markdown_calls == []
    assert document.closed


def test_pdf_with_images_uses_pymupdf_markdown(monkeypatch):
    document = _FakePdfDocument(
        [_FakePdfPage("Introductory text", has_image=True)],
        markdown="Introductory text\n\n![Photo](data:image/png;base64,AA==)",
    )
    _install_fake_pymupdf(monkeypatch, document)

    result = pc1_cups.pdf_to_markdown(b"%PDF-1.7 fake", "Manual")

    assert result.startswith(b"# Manual")
    assert b"data:image/png;base64" in result
    assert document.markdown_calls == [
        {"embed_images": True, "dpi": 72, "use_ocr": False}
    ]


def test_text_only_pdf_uses_pymupdf_text_without_markdown_rendering(monkeypatch):
    document = _FakePdfDocument([_FakePdfPage("Readable text")])
    _install_fake_pymupdf(monkeypatch, document)

    assert pc1_cups.pdf_to_markdown(b"%PDF-1.7 fake", "Manual") == (
        b"# Manual\n\nReadable text\n"
    )
    assert document.markdown_calls == []


def test_pymupdf_conversion_enforces_markdown_size_limit(monkeypatch, tmp_path):
    document = _FakePdfDocument(
        [_FakePdfPage("Readable text", has_image=True)],
        markdown="x" * pc1_cups.MAX_MARKDOWN_BYTES,
    )
    _install_fake_pymupdf(monkeypatch, document)

    with pytest.raises(pc1_cups.CUPSPrintError, match="too large to print"):
        pc1_cups._pymupdf_pdf_to_markdown(tmp_path / "job.pdf", "Manual")

    assert document.closed


def test_scanned_pdf_uses_pymupdf_ocr(monkeypatch):
    page = _FakePdfPage(ocr_text="Recognized words")
    document = _FakePdfDocument([page])
    _install_fake_pymupdf(monkeypatch, document)

    result = pc1_cups.pdf_to_markdown(b"%PDF-1.7 fake", "Scanned")

    assert result == b"# Scanned\n\nRecognized words\n"
    assert page.ocr_calls == [
        {"language": "eng", "dpi": 180, "full": True}
    ]
    assert document.closed


def test_image_only_pdf_with_image_filename_preserves_image(monkeypatch):
    document = _FakePdfDocument(
        [_FakePdfPage(has_image=True)],
        markdown="![Photo](data:image/png;base64,AA==)",
        metadata={"title": "photo.jpg (JPEG Image, 1440 x 1920 pixels)"},
    )
    _install_fake_pymupdf(monkeypatch, document)

    result = pc1_cups.pdf_to_markdown(b"%PDF-1.7 fake", "Preview job")

    assert b"data:image/png;base64" in result
    assert document.markdown_calls == [
        {"embed_images": True, "dpi": 72, "use_ocr": False}
    ]
    assert document.pages[0].ocr_calls == []


def test_scanned_pdf_with_image_content_still_uses_ocr(monkeypatch):
    page = _FakePdfPage(has_image=True, ocr_text="Recognized scanned text")
    document = _FakePdfDocument(
        [page],
        metadata={"title": "scanned-document.pdf"},
    )
    _install_fake_pymupdf(monkeypatch, document)

    result = pc1_cups.pdf_to_markdown(b"%PDF-1.7 fake", "Scanned document")

    assert result == b"# Scanned document\n\nRecognized scanned text\n"
    assert page.ocr_calls == [
        {"language": "eng", "dpi": 180, "full": True}
    ]
    assert document.markdown_calls == []


def test_scanned_pdf_reports_missing_tesseract(monkeypatch):
    class _PageWithoutTesseract(_FakePdfPage):
        def get_textpage_ocr(self, **_kwargs):
            raise RuntimeError("No tessdata specified and Tesseract is not installed")

    document = _FakePdfDocument([_PageWithoutTesseract()])
    _install_fake_pymupdf(monkeypatch, document)

    with pytest.raises(
        pc1_cups.CUPSPrintError,
        match="install tesseract-ocr with English language data",
    ):
        pc1_cups.pdf_to_markdown(b"%PDF-1.7 fake", "Scanned")

    assert document.closed


def test_pdf_page_limit_is_reported_before_text_extraction(monkeypatch):
    class _UnreachablePage(_FakePdfPage):
        def get_text(self, _kind, **_kwargs):
            pytest.fail("Page extraction should not run after the page limit")

    document = _FakePdfDocument([_UnreachablePage() for _ in range(6)])
    _install_fake_pymupdf(monkeypatch, document)

    with pytest.raises(pc1_cups.CUPSPrintError, match="up to 5 PDF pages"):
        pc1_cups.pdf_to_markdown(
            b"%PDF-1.7 fake",
            "Manual",
            max_pages=5,
        )

    assert document.closed


@pytest.mark.parametrize(
    ("document", "content_type"),
    [
        (b"UNIRAST\x00raster", "image/urf"),
        (b"RaS2raster", "image/pwg-raster"),
        (b"RaS3raster", "image/pwg-raster"),
    ],
)
def test_raster_documents_are_converted_and_preserved_as_images(
    document, content_type, monkeypatch
):
    calls = []
    converted = []

    def fake_run(command, **kwargs):
        calls.append(command[0])
        if command[0] == "cupsfilter":
            kwargs["stdout"].write(b"%PDF-1.7 converted")
            calls.append(command[command.index("-i") + 1])
            assert "PPD" not in kwargs["env"]
            assert "CONTENT_TYPE" not in kwargs["env"]
        return SimpleNamespace(stdout=b"")

    def fake_conversion(pdf_path, title):
        converted.append((pdf_path.exists(), title))
        return b"# Mac print\n\n![Page](data:image/png;base64,AA==)\n"

    monkeypatch.setenv("PPD", "/etc/cups/paper-console.ppd")
    monkeypatch.setenv("CONTENT_TYPE", content_type)
    monkeypatch.setattr(pc1_cups.subprocess, "run", fake_run)
    monkeypatch.setattr(
        pc1_cups,
        "_pymupdf_pdf_to_markdown",
        lambda path, title, *, max_pages, use_ocr: fake_conversion(path, title)
        if max_pages == 10 and not use_ocr
        else pytest.fail("Raster conversion must skip OCR and enforce the page cap"),
    )

    result = pc1_cups.document_to_markdown(document, "Mac print")

    assert result == b"# Mac print\n\n![Page](data:image/png;base64,AA==)\n"
    assert calls == ["cupsfilter", content_type]
    assert converted == [(True, "Mac print")]


def test_raster_page_limit_is_checked_before_markdown_conversion(monkeypatch):
    calls = []

    def fake_run(command, **kwargs):
        calls.append(command[0])
        if command[0] == "cupsfilter":
            kwargs["stdout"].write(b"%PDF-1.7 converted")
        return SimpleNamespace(stdout=b"")

    monkeypatch.setattr(pc1_cups.subprocess, "run", fake_run)
    document = _FakePdfDocument([_FakePdfPage(), _FakePdfPage()])
    _install_fake_pymupdf(monkeypatch, document)

    with pytest.raises(pc1_cups.CUPSPrintError, match="up to 1 pages"):
        pc1_cups._raster_to_markdown(
            b"UNIRAST\x00raster",
            "Mac print",
            "image/urf",
            max_pages=1,
        )

    assert calls == ["cupsfilter"]
    assert document.markdown_calls == []
    assert document.closed


def test_filter_reads_the_configured_pdf_page_limit(tmp_path, monkeypatch):
    settings_path = tmp_path / "filter-settings.json"
    settings_path.write_text('{"max_pdf_pages": 4}', encoding="utf-8")
    monkeypatch.setattr(pc1_cups, "CUPS_FILTER_CONFIG_PATH", settings_path)

    assert pc1_cups._validated_page_limit(pc1_cups._load_filter_settings()) == 4


def test_pdf_page_limit_defaults_to_five_and_allows_ten():
    assert CupsPrinterConfig().max_pdf_pages == 5
    assert CupsPrinterConfig(max_pdf_pages=10).max_pdf_pages == 10
    assert pc1_cups._validated_page_limit({}) == 5
    assert pc1_cups._validated_page_limit({"max_pdf_pages": 10}) == 10


def test_blank_pdf_text_is_rejected(monkeypatch):
    document = _FakePdfDocument([_FakePdfPage()])
    _install_fake_pymupdf(monkeypatch, document)

    with pytest.raises(pc1_cups.CUPSPrintError, match="no printable text"):
        pc1_cups.pdf_to_markdown(b"%PDF-1.7 fake", "Scanned document")

    assert document.closed


def test_runtime_settings_are_global_not_print_endpoint_coupled(tmp_path, monkeypatch):
    project_root = _write_runtime_settings(tmp_path, monkeypatch, max_pages=7)

    assert pc1_cups._load_runtime_settings() == {
        "enabled": True,
        "token": "t" * 43,
        "max_pdf_pages": 7,
    }
    assert (project_root / "config.json").exists()


def test_enabled_cups_settings_get_a_strong_token():
    config = CupsPrinterConfig(enabled=True, token="short")

    assert cups_printing.ensure_token(config) is True
    assert len(config.token) >= 32


def test_reconcile_reports_the_state_applied_by_the_helper(monkeypatch):
    monkeypatch.setattr(cups_printing.platform, "system", lambda: "Linux")
    monkeypatch.setattr(
        cups_printing.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0,
            stdout="Created service link\ndisabled\n",
            stderr="",
        ),
    )

    cups_printing.reconcile()

    assert cups_printing.get_status() == {
        "state": "disabled",
        "message": "Computer printing is disabled.",
    }


def test_reconcile_explains_missing_passwordless_setup_permission(monkeypatch):
    monkeypatch.setattr(cups_printing.platform, "system", lambda: "Linux")
    monkeypatch.setattr(
        cups_printing.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=1,
            stdout="",
            stderr="sudo: a password is required",
        ),
    )

    cups_printing.reconcile()

    assert cups_printing.get_status() == {
        "state": "error",
        "message": (
            "The CUPS helper needs a one-time administrator permission update "
            "on PC-1. The web app cannot grant root access; update device "
            "provisioning, then retry."
        ),
    }


def test_settings_save_precedes_cups_reconciliation(monkeypatch):
    previous = Settings()
    monkeypatch.setattr(main_module, "settings", previous)
    monkeypatch.setattr(config_module, "settings", previous)
    events = []

    def save_settings(snapshot):
        events.append(("saved", snapshot.cups_printer.token))

    def reconcile():
        config = main_module.settings.cups_printer
        events.append(("reconciled", config.enabled, config.token))

    async def reconcile_slack():
        events.append(("slack",))

    monkeypatch.setattr(main_module, "save_config", save_settings)
    monkeypatch.setattr(main_module.cups_printing, "reconcile", reconcile)
    monkeypatch.setattr(main_module.slack_manager, "reconcile", reconcile_slack)

    new_settings = Settings(
        **{
            **previous.model_dump(),
            "cups_printer": CupsPrinterConfig(enabled=True),
        }
    )
    background_tasks = BackgroundTasks()
    response = asyncio.run(
        main_module.update_settings(new_settings, background_tasks)
    )
    asyncio.run(background_tasks())

    token = response["config"].cups_printer.token
    assert len(token) >= 32
    assert events == [
        ("saved", token),
        ("reconciled", True, token),
        ("slack",),
    ]


def test_reload_settings_persists_generated_cups_token_before_reconciliation(monkeypatch):
    previous = Settings()
    loaded = Settings(cups_printer=CupsPrinterConfig(enabled=True, token=""))
    monkeypatch.setattr(main_module, "settings", previous)
    monkeypatch.setattr(config_module, "settings", previous)
    monkeypatch.setattr(main_module, "load_config", lambda: loaded)
    events = []

    def save_settings(snapshot):
        events.append(("saved", snapshot.cups_printer.token))

    def reconcile():
        events.append(
            (
                "reconciled",
                main_module.settings.cups_printer.enabled,
                main_module.settings.cups_printer.token,
            )
        )

    monkeypatch.setattr(main_module, "save_config", save_settings)
    monkeypatch.setattr(main_module.cups_printing, "reconcile", reconcile)

    background_tasks = BackgroundTasks()
    response = asyncio.run(main_module.reload_settings(background_tasks))
    asyncio.run(background_tasks())

    token = response["config"].cups_printer.token
    assert len(token) >= 32
    assert events == [("saved", token), ("reconciled", True, token)]


@pytest.mark.parametrize(
    "device_uri",
    [
        "pc1://other",
        "pc1://localhost/computer-print",
        "pc1://localhost?token=secret",
        "pc1://user@localhost",
        "http://localhost",
    ],
)
def test_backend_rejects_noncanonical_printer_uris(device_uri):
    with pytest.raises(pc1_cups.CUPSPrintError, match="does not match"):
        pc1_cups._validate_device_uri(device_uri)


def test_backend_posts_markdown_to_authenticated_local_print_route(
    tmp_path, monkeypatch
):
    _write_runtime_settings(tmp_path, monkeypatch)
    observed = {}

    class _Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def read(self):
            return b'{"status":"printed"}'

    def fake_urlopen(request, timeout):
        observed["url"] = request.full_url
        observed["authorization"] = request.get_header("Authorization")
        observed["body"] = request.data
        observed["timeout"] = timeout
        return _Response()

    monkeypatch.setattr(pc1_cups, "urlopen", fake_urlopen)

    result = pc1_cups.submit_markdown(
        "pc1://localhost", "Report", b"# Report\n\nBody\n"
    )

    assert result == pc1_cups.BACKEND_OK
    assert observed == {
        "url": "http://127.0.0.1:8000/api/printer/cups",
        "authorization": f"Bearer {'t' * 43}",
        "body": b"# Report\n\nBody\n",
        "timeout": 65,
    }


@pytest.mark.parametrize(
    ("image_format", "content_type"),
    [("PNG", "image/png"), ("JPEG", "image/jpeg")],
)
def test_backend_posts_raw_image_with_its_content_type(
    tmp_path, monkeypatch, image_format, content_type
):
    _write_runtime_settings(tmp_path, monkeypatch)
    observed = {}

    class _Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def read(self):
            return b'{"status":"printed"}'

    def fake_urlopen(request, timeout):
        observed["url"] = request.full_url
        observed["authorization"] = request.get_header("Authorization")
        observed["content_type"] = request.get_header("Content-type")
        observed["body"] = request.data
        observed["timeout"] = timeout
        return _Response()

    monkeypatch.setattr(pc1_cups, "urlopen", fake_urlopen)
    image = _image_bytes(image_format)

    assert pc1_cups.submit_image("pc1://localhost", image, content_type) == (
        pc1_cups.BACKEND_OK
    )
    assert observed == {
        "url": "http://127.0.0.1:8000/api/printer/cups",
        "authorization": f"Bearer {'t' * 43}",
        "content_type": content_type,
        "body": image,
        "timeout": 65,
    }


@pytest.mark.parametrize(
    ("arguments", "filename"),
    [
        (["42", "sean", "Test receipt", "1", ""], None),
        (["42", "sean", "Test receipt", "1", "", "/tmp/job.pdf"], "/tmp/job.pdf"),
    ],
)
def test_backend_uses_cups_environment_and_standard_job_arguments(
    arguments, filename, monkeypatch
):
    observed = {}
    markdown = b"# Test receipt\n\nReadable text\n"
    monkeypatch.setenv("DEVICE_URI", "pc1://localhost")
    monkeypatch.setattr(
        pc1_cups,
        "_read_cups_input",
        lambda value: observed.update(filename=value) or markdown,
    )

    def fake_submit(device_uri, title, submitted_markdown):
        observed.update(
            device_uri=device_uri,
            title=title,
            markdown=submitted_markdown,
        )
        return pc1_cups.BACKEND_OK

    monkeypatch.setattr(pc1_cups, "submit_markdown", fake_submit)

    assert pc1_cups.run_backend(arguments) == pc1_cups.BACKEND_OK
    assert observed == {
        "filename": filename,
        "device_uri": "pc1://localhost",
        "title": "Test receipt",
        "markdown": markdown,
    }


@pytest.mark.parametrize(
    ("image_format", "content_type"),
    [("PNG", "image/png"), ("JPEG", "image/jpeg")],
)
def test_backend_routes_raw_images_to_image_submission(
    image_format, content_type, monkeypatch
):
    image = _image_bytes(image_format)
    observed = {}
    monkeypatch.setenv("DEVICE_URI", "pc1://localhost")
    monkeypatch.setattr(pc1_cups, "_read_cups_input", lambda _filename: image)

    def fake_submit(device_uri, submitted_image, submitted_type):
        observed.update(
            device_uri=device_uri,
            image=submitted_image,
            content_type=submitted_type,
        )
        return pc1_cups.BACKEND_OK

    monkeypatch.setattr(pc1_cups, "submit_image", fake_submit)

    assert pc1_cups.run_backend(["42", "sean", "Photo", "1", ""]) == (
        pc1_cups.BACKEND_OK
    )
    assert observed == {
        "device_uri": "pc1://localhost",
        "image": image,
        "content_type": content_type,
    }


def test_backend_rejects_missing_device_uri(monkeypatch, capsys):
    monkeypatch.delenv("DEVICE_URI", raising=False)

    assert (
        pc1_cups.run_backend(["42", "sean", "Test receipt", "1", ""])
        == pc1_cups.BACKEND_FAILED
    )
    assert "CUPS did not provide a device URI." in capsys.readouterr().err


def test_backend_does_not_discover_a_disabled_printer(tmp_path, monkeypatch, capsys):
    _write_runtime_settings(tmp_path, monkeypatch, enabled=False)

    assert pc1_cups.run_backend([]) == pc1_cups.BACKEND_OK
    assert capsys.readouterr().out == ""


def test_backend_retries_paper_out_responses(tmp_path, monkeypatch):
    _write_runtime_settings(tmp_path, monkeypatch)

    def paper_out(*_args, **_kwargs):
        raise HTTPError(
            "http://127.0.0.1:8000/api/printer/cups",
            503,
            "Paper out",
            {},
            None,
        )

    monkeypatch.setattr(pc1_cups, "urlopen", paper_out)

    assert (
        pc1_cups.submit_markdown(
            "pc1://localhost", "Report", b"# Report\n\nBody\n"
        )
        == pc1_cups.BACKEND_RETRY_CURRENT
    )


def test_print_route_authenticates_and_uses_markdown_receipt_renderer(monkeypatch):
    token = "secure-test-token" * 3
    monkeypatch.setattr(
        main_module,
        "settings",
        SimpleNamespace(
            cups_printer=CupsPrinterConfig(enabled=True, token=token),
            max_print_lines=123,
        ),
    )
    fake_printer = SimpleNamespace(paper_out=False)
    monkeypatch.setattr(main_module, "printer", fake_printer)
    monkeypatch.setattr(main_module, "try_begin_print_job", lambda **_kwargs: True)
    monkeypatch.setattr(
        main_module,
        "clear_print_reservation",
        lambda **_kwargs: None,
    )
    calls = []

    def print_job(printer, markdown, max_lines):
        calls.append((printer, markdown, max_lines))
        return {"status": "printed"}

    monkeypatch.setattr(main_module.cups_printing, "print_markdown_job", print_job)
    result = asyncio.run(
        main_module.receive_cups_print(
            _make_request(
                b"# A document\n\nReadable text\n",
                token=token,
            )
        )
    )

    assert result.status_code == 200
    assert json.loads(result.body) == {"status": "printed"}
    assert calls == [(fake_printer, "# A document\n\nReadable text\n", 123)]


@pytest.mark.parametrize(
    ("image_format", "content_type"),
    [("PNG", "image/png"), ("JPEG", "image/jpeg")],
)
def test_print_route_renders_raw_image(monkeypatch, image_format, content_type):
    token = "secure-test-token" * 3
    monkeypatch.setattr(
        main_module,
        "settings",
        SimpleNamespace(
            cups_printer=CupsPrinterConfig(enabled=True, token=token),
            max_print_lines=2000,
        ),
    )
    printer = CapturePrinter(width=PRINTER_WIDTH)
    monkeypatch.setattr(main_module, "printer", printer)
    monkeypatch.setattr(main_module, "try_begin_print_job", lambda **_kwargs: True)
    monkeypatch.setattr(
        main_module,
        "clear_print_reservation",
        lambda **_kwargs: None,
    )
    image = _image_bytes(image_format)

    response = asyncio.run(
        main_module.receive_cups_print(
            _make_request(
                image,
                content_type=content_type,
                token=token,
            )
        )
    )

    assert response.status_code == 200
    assert json.loads(response.body)["status"] == "printed"
    assert printer.captured_bitmaps


def test_print_route_rejects_image_content_type_mismatch(monkeypatch):
    token = "secure-test-token" * 3
    monkeypatch.setattr(
        main_module,
        "settings",
        SimpleNamespace(
            cups_printer=CupsPrinterConfig(enabled=True, token=token),
            max_print_lines=2000,
        ),
    )
    monkeypatch.setattr(
        main_module,
        "printer",
        CapturePrinter(width=PRINTER_WIDTH),
    )
    monkeypatch.setattr(main_module, "try_begin_print_job", lambda **_kwargs: True)
    monkeypatch.setattr(
        main_module,
        "clear_print_reservation",
        lambda **_kwargs: None,
    )

    response = asyncio.run(
        main_module.receive_cups_print(
            _make_request(
                _image_bytes("PNG"),
                content_type="image/jpeg",
                token=token,
            )
        )
    )

    assert response.status_code == 400
    assert "Image format does not match" in json.loads(response.body)["detail"]


def test_print_route_rejects_invalid_cups_token_before_reserving_printer(monkeypatch):
    monkeypatch.setattr(
        main_module,
        "settings",
        SimpleNamespace(
            cups_printer=CupsPrinterConfig(enabled=True, token="valid-token"),
            max_print_lines=200,
        ),
    )
    reservations = []
    monkeypatch.setattr(
        main_module,
        "try_begin_print_job",
        lambda **_kwargs: reservations.append(True) or True,
    )

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(
            main_module.receive_cups_print(
                _make_request(b"# Print\n", token="wrong-token")
            )
        )

    assert exc_info.value.status_code == 401
    assert reservations == []


def test_slow_print_route_returns_accepted_and_keeps_job_running(monkeypatch):
    token = "secure-test-token" * 3
    monkeypatch.setattr(
        main_module,
        "settings",
        SimpleNamespace(
            cups_printer=CupsPrinterConfig(enabled=True, token=token),
            max_print_lines=200,
        ),
    )
    monkeypatch.setattr(main_module, "printer", SimpleNamespace(paper_out=False))
    monkeypatch.setattr(main_module, "try_begin_print_job", lambda **_kwargs: True)
    monkeypatch.setattr(main_module, "_CUPS_PRINT_WAIT_SECONDS", 0.001)
    completed = []

    async def slow_job(_markdown):
        await asyncio.sleep(0.02)
        completed.append(True)
        return {"status": "printed"}

    monkeypatch.setattr(main_module, "_run_cups_print_job", slow_job)

    async def exercise_route():
        response = await main_module.receive_cups_print(
            _make_request(b"# Long receipt\n", token=token)
        )
        assert response.status_code == 202
        assert not completed
        await asyncio.gather(*main_module._cups_print_wait_tasks)

    asyncio.run(exercise_route())
    assert completed == [True]
