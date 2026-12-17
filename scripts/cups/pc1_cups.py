#!/usr/bin/python3
"""CUPS filter and backend for reflowing Paper Console print jobs."""

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

CUPS_PROJECT_ROOT_PATH = Path("/etc/cups/pc1-project-root")
CUPS_FILTER_CONFIG_PATH = Path("/etc/cups/pc1-settings.json")
MAX_INPUT_BYTES = 20 * 1024 * 1024
MAX_MARKDOWN_BYTES = 2 * 1024 * 1024
MAX_IMAGE_BYTES = 5 * 1024 * 1024
DEFAULT_PDF_PAGES = 5
MAX_PDF_PAGES = 10
MAX_RASTER_PAGES = 10
BACKEND_OK = 0
BACKEND_FAILED = 1
BACKEND_CANCEL = 5
BACKEND_RETRY_CURRENT = 7
MARKDOWN_ESCAPE_CHARS = frozenset(r"\`*_{}[]()#+-.!|>~")
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
IMAGE_FILE_SUFFIXES = frozenset(
    {".bmp", ".gif", ".heic", ".jpeg", ".jpg", ".png", ".tif", ".tiff", ".webp"}
)
IMAGE_TYPE_PATTERN = re.compile(
    r"\(\s*(?:bmp|gif|heic|jpe?g|png|tiff?|webp)\s+image\b",
    re.IGNORECASE,
)


class CUPSPrintError(RuntimeError):
    pass


def markdown_escape(text: str) -> str:
    return "".join(
        f"\\{character}" if character in MARKDOWN_ESCAPE_CHARS else character
        for character in text
    )


def _clean_extracted_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\f", "\n\n")
    text = "".join(
        character
        for character in text
        if character in "\n\t" or ord(character) >= 32
    )
    lines = [line.rstrip() for line in text.split("\n")]
    cleaned = []
    blank_lines = 0
    for line in lines:
        if not line.strip():
            blank_lines += 1
            if blank_lines <= 2:
                cleaned.append("")
            continue
        blank_lines = 0
        cleaned.append(markdown_escape(line))
    return "\n".join(cleaned).strip()


def markdown_from_text(text: str, title: str) -> bytes:
    body = _clean_extracted_text(text)
    if not body:
        raise CUPSPrintError("The document contains no printable text.")
    heading = markdown_escape(re.sub(r"\s+", " ", title).strip() or "Print Job")
    markdown = f"# {heading}\n\n{body}\n"
    encoded = markdown.encode("utf-8")
    if len(encoded) > MAX_MARKDOWN_BYTES:
        raise CUPSPrintError("Extracted text is too large to print as one receipt.")
    return encoded


def _raw_image_content_type(document: bytes) -> str | None:
    if document.startswith(PNG_SIGNATURE):
        return "image/png"
    if document.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    return None


def pdf_to_markdown(
    pdf_bytes: bytes,
    title: str,
    max_pages: int = DEFAULT_PDF_PAGES,
) -> bytes:
    return _pymupdf_pdf_to_markdown(
        pdf_bytes,
        title,
        max_pages=max_pages,
    )


def _pymupdf_pdf_to_markdown(
    pdf_source: bytes | Path,
    title: str,
    max_pages: int | None = DEFAULT_PDF_PAGES,
    *,
    use_ocr: bool = True,
) -> bytes:
    try:
        import pymupdf
    except ModuleNotFoundError as exc:
        raise CUPSPrintError(f"PDF support is unavailable: {exc}") from exc

    try:
        if isinstance(pdf_source, bytes):
            document = pymupdf.open(stream=pdf_source, filetype="pdf")
        else:
            document = pymupdf.open(pdf_source)
    except (OSError, RuntimeError, ValueError) as exc:
        raise CUPSPrintError(f"PDF could not be opened: {exc}") from exc

    try:
        page_count = document.page_count
        if max_pages is not None and page_count > max_pages:
            unit = "PDF pages" if use_ocr else "pages"
            raise CUPSPrintError(
                f"This printer accepts up to {max_pages} {unit} per job."
            )
        if page_count == 0:
            raise CUPSPrintError("The PDF contains no printable content.")

        pages = [document.load_page(index) for index in range(page_count)]
        if not use_ocr:
            markdown = _document_to_markdown(document)
        else:
            page_text = []
            for page in pages:
                text = page.get_text("text", sort=True)
                if not isinstance(text, str):
                    raise CUPSPrintError("PyMuPDF returned invalid extracted text.")
                page_text.append(text)

            has_images = any(page.get_images(full=True) for page in pages)
            if not any(text.strip() for text in page_text):
                if has_images and _pdf_looks_like_image_print(document, title):
                    markdown = _document_to_markdown(document)
                else:
                    return _ocr_pdf_to_markdown(pages, title)
            elif has_images:
                markdown = _document_to_markdown(document)
            else:
                return markdown_from_text("\f".join(page_text), title)

        body = markdown.strip()
        if not body:
            raise CUPSPrintError("The PDF contains no printable content.")
        heading = markdown_escape(re.sub(r"\s+", " ", title).strip() or "Print Job")
        encoded = f"# {heading}\n\n{body}\n".encode("utf-8")
        if len(encoded) > MAX_MARKDOWN_BYTES:
            raise CUPSPrintError("Extracted text and images are too large to print.")
        return encoded
    finally:
        document.close()


def _pdf_looks_like_image_print(document, job_title: str) -> bool:
    metadata = document.metadata
    pdf_title = metadata.get("title") if isinstance(metadata, dict) else None
    candidates = [job_title]
    if isinstance(pdf_title, str):
        candidates.insert(0, pdf_title)
    for candidate in candidates:
        candidate = candidate.strip()
        if IMAGE_TYPE_PATTERN.search(candidate) or any(
            re.search(
                rf"{re.escape(suffix)}(?=$|\s|\(|\[)",
                candidate,
                re.IGNORECASE,
            )
            for suffix in IMAGE_FILE_SUFFIXES
        ):
            return True
    return False


def _document_to_markdown(document) -> str:
    converter = getattr(document, "to_markdown", None)
    if not callable(converter):
        raise CUPSPrintError(
            "The installed PyMuPDF version does not support Markdown conversion."
        )
    try:
        result = converter(
            embed_images=True,
            dpi=72,
            use_ocr=False,
        )
    except (RuntimeError, ValueError) as exc:
        raise CUPSPrintError(f"PDF Markdown conversion failed: {exc}") from exc
    if not isinstance(result, str):
        raise CUPSPrintError("PyMuPDF returned an invalid Markdown document.")
    return result


def _ocr_pdf_to_markdown(pages, title: str) -> bytes:
    page_text = []
    for page in pages:
        try:
            textpage = page.get_textpage_ocr(language="eng", dpi=180, full=True)
            text = page.get_text("text", textpage=textpage, sort=True)
        except (RuntimeError, ValueError) as exc:
            detail = str(exc)
            if "tesseract" in detail.lower() and (
                "not installed" in detail.lower() or "tessdata" in detail.lower()
            ):
                detail = (
                    "OCR support is unavailable; install tesseract-ocr "
                    "with English language data."
                )
            raise CUPSPrintError(f"Document OCR failed: {detail}") from exc
        if not isinstance(text, str):
            raise CUPSPrintError("PyMuPDF returned invalid OCR text.")
        page_text.append(text)
    return markdown_from_text("\f".join(page_text), title)


def _raster_content_type(document: bytes) -> str | None:
    if document.startswith(b"UNIRAST\x00"):
        return "image/urf"
    if document.startswith((b"RaS2", b"RaS3")):
        return "image/pwg-raster"
    return None


def _raster_to_markdown(
    document: bytes,
    title: str,
    content_type: str,
    max_pages: int,
) -> bytes:
    with tempfile.TemporaryDirectory(prefix="pc1-cups-raster-") as directory:
        input_path = Path(directory) / "job.raster"
        pdf_path = Path(directory) / "job.pdf"
        input_path.write_bytes(document)

        env = os.environ.copy()
        for key in ("CONTENT_TYPE", "FINAL_CONTENT_TYPE", "PPD", "DEVICE_URI"):
            env.pop(key, None)
        try:
            with pdf_path.open("wb") as output:
                subprocess.run(
                    [
                        "cupsfilter",
                        "-i",
                        content_type,
                        "-m",
                        "application/pdf",
                        str(input_path),
                    ],
                    check=True,
                    stdout=output,
                    stderr=subprocess.PIPE,
                    timeout=60,
                    env=env,
                )
        except FileNotFoundError as exc:
            raise CUPSPrintError(
                "AirPrint raster support is unavailable; install cups-filters."
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise CUPSPrintError("Raster document conversion timed out.") from exc
        except subprocess.CalledProcessError as exc:
            detail = (exc.stderr or b"").decode(
                "utf-8", errors="replace"
            ).strip()
            raise CUPSPrintError(
                detail or "The raster document could not be converted."
            ) from exc

        if pdf_path.stat().st_size > MAX_INPUT_BYTES:
            raise CUPSPrintError("Converted raster document is too large.")
        return _pymupdf_pdf_to_markdown(
            pdf_path,
            title,
            max_pages=max_pages,
            use_ocr=False,
        )


def document_to_markdown(
    document: bytes,
    title: str,
    max_pdf_pages: int = DEFAULT_PDF_PAGES,
) -> bytes:
    if len(document) > MAX_INPUT_BYTES:
        raise CUPSPrintError("Print job is too large.")
    raster_type = _raster_content_type(document)
    if raster_type:
        return _raster_to_markdown(
            document,
            title,
            raster_type,
            max_pages=MAX_RASTER_PAGES,
        )
    if document.startswith(b"%PDF-"):
        return pdf_to_markdown(document, title, max_pages=max_pdf_pages)
    try:
        text = document.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise CUPSPrintError(
            "Unsupported print format. Send PDF, UTF-8 text, or AirPrint raster."
        ) from exc
    if "\x00" in text:
        raise CUPSPrintError(
            "Unsupported print format. Send PDF, UTF-8 text, or AirPrint raster."
        )
    return markdown_from_text(text, title)


def _read_cups_input(filename: str | None) -> bytes:
    if filename and filename != "-":
        path = Path(filename)
        if path.stat().st_size > MAX_INPUT_BYTES:
            raise CUPSPrintError("Print job is too large.")
        data = path.read_bytes()
    else:
        data = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
    if len(data) > MAX_INPUT_BYTES:
        raise CUPSPrintError("Print job is too large.")
    return data


def _load_filter_settings() -> dict:
    try:
        settings = json.loads(
            CUPS_FILTER_CONFIG_PATH.read_text(encoding="utf-8")
        )
    except (OSError, json.JSONDecodeError) as exc:
        raise CUPSPrintError("CUPS filter settings are unavailable.") from exc
    if not isinstance(settings, dict):
        raise CUPSPrintError("CUPS filter settings are invalid.")
    return settings


def run_filter(arguments: list[str]) -> int:
    if len(arguments) < 5:
        print("ERROR: Invalid CUPS filter arguments.", file=sys.stderr)
        return 1
    title = arguments[2]
    filename = arguments[5] if len(arguments) > 5 else None
    try:
        filter_config = _load_filter_settings()
        max_pages = _validated_page_limit(filter_config)
        document = _read_cups_input(filename)
        content_type = _raw_image_content_type(document)
        if content_type:
            if len(document) > MAX_IMAGE_BYTES:
                raise CUPSPrintError("Image is too large to print.")
            output = document
        else:
            output = document_to_markdown(
                document,
                title,
                max_pdf_pages=max_pages,
            )
    except (CUPSPrintError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    sys.stdout.buffer.write(output)
    return 0


def _load_runtime_settings() -> dict:
    try:
        project_root = Path(
            CUPS_PROJECT_ROOT_PATH.read_text(encoding="utf-8").strip()
        )
        if not project_root.is_absolute():
            raise ValueError("project_root must be absolute")
        app_config = json.loads(
            (project_root / "config.json").read_text(encoding="utf-8")
        )
    except (KeyError, OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise CUPSPrintError(
            "Could not read the Paper Console computer-printing settings."
        ) from exc
    if not isinstance(app_config, dict):
        raise CUPSPrintError("Paper Console settings are invalid.")
    config = app_config.get("cups_printer")
    if not isinstance(config, dict):
        raise CUPSPrintError("Computer printing settings are missing.")
    return config


def _validated_page_limit(config: dict) -> int:
    max_pages = config.get("max_pdf_pages", DEFAULT_PDF_PAGES)
    if (
        isinstance(max_pages, bool)
        or not isinstance(max_pages, int)
        or not 1 <= max_pages <= MAX_PDF_PAGES
    ):
        raise CUPSPrintError("The configured PDF page limit must be between 1 and 10.")
    return max_pages


def _validate_device_uri(device_uri: str) -> None:
    parsed = urlsplit(device_uri)
    if (
        parsed.scheme != "pc1"
        or parsed.netloc != "localhost"
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        raise CUPSPrintError("CUPS queue does not match the Paper Console printer.")


def _print_to_stderr(kind: str, message: str) -> None:
    print(f"{kind}: {message}", file=sys.stderr, flush=True)


def _submit_payload(
    device_uri: str,
    payload: bytes,
    content_type: str,
) -> int:
    try:
        _validate_device_uri(device_uri)
        cups_config = _load_runtime_settings()
        if cups_config.get("enabled") is not True:
            raise CUPSPrintError("Computer printing is disabled.")
        token = cups_config.get("token")
        if not isinstance(token, str) or len(token) < 32:
            raise CUPSPrintError("Computer printing has no valid authentication token.")
    except CUPSPrintError as exc:
        _print_to_stderr("ERROR", str(exc))
        return BACKEND_FAILED

    url = "http://127.0.0.1:8000/api/printer/cups"
    request = Request(
        url,
        data=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": content_type,
            "User-Agent": "Paper-Console-CUPS/1.0",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=65) as response:
            body = response.read().decode("utf-8", errors="replace")
            if response.status == 202:
                _print_to_stderr("INFO", "Print accepted; it may still be printing.")
                return BACKEND_OK
            if response.status == 200:
                try:
                    result = json.loads(body)
                except json.JSONDecodeError:
                    result = {}
                if result.get("status") == "printed":
                    _print_to_stderr("INFO", "Print completed.")
                    return BACKEND_OK
            _print_to_stderr("ERROR", f"Unexpected response from printer: {body[:500]}")
            return BACKEND_FAILED
    except HTTPError as exc:
        detail = exc.read(500).decode("utf-8", errors="replace")
        if exc.code == 409:
            _print_to_stderr("INFO", "Print cancelled at the Paper Console.")
            return BACKEND_CANCEL
        if exc.code in (423, 503):
            _print_to_stderr("STATE", detail or "Printer is busy or out of paper.")
            return BACKEND_RETRY_CURRENT
        _print_to_stderr("ERROR", f"Paper Console rejected the job ({exc.code}): {detail}")
        return BACKEND_FAILED
    except (URLError, TimeoutError, OSError) as exc:
        _print_to_stderr("STATE", f"Paper Console is temporarily unavailable: {exc}")
        return BACKEND_RETRY_CURRENT


def submit_markdown(device_uri: str, job_title: str, markdown: bytes) -> int:
    if len(markdown) > MAX_MARKDOWN_BYTES or not markdown.startswith(b"# ") or not markdown.strip():
        _print_to_stderr(
            "ERROR",
            "CUPS did not provide a valid reflowed Markdown document.",
        )
        return BACKEND_FAILED
    return _submit_payload(
        device_uri,
        markdown,
        "text/markdown; charset=utf-8",
    )


def submit_image(device_uri: str, image_bytes: bytes, content_type: str) -> int:
    if (
        len(image_bytes) > MAX_IMAGE_BYTES
        or content_type not in ("image/png", "image/jpeg")
        or _raw_image_content_type(image_bytes) != content_type
    ):
        _print_to_stderr("ERROR", "CUPS did not provide a valid PNG or JPEG image.")
        return BACKEND_FAILED
    return _submit_payload(device_uri, image_bytes, content_type)


def run_backend(arguments: list[str]) -> int:
    if not arguments:
        try:
            cups_config = _load_runtime_settings()
            token = cups_config.get("token")
            if (
                cups_config.get("enabled") is not True
                or not isinstance(token, str)
                or len(token) < 32
            ):
                return BACKEND_OK
        except CUPSPrintError:
            return BACKEND_OK
        print('direct pc1://localhost "Paper Console" "Paper Console"')
        return BACKEND_OK
    if len(arguments) < 5:
        _print_to_stderr("ERROR", "Invalid CUPS backend arguments.")
        return BACKEND_FAILED
    device_uri = os.environ.get("DEVICE_URI", "")
    if not device_uri:
        _print_to_stderr("ERROR", "CUPS did not provide a device URI.")
        return BACKEND_FAILED
    _job_id, _user, title, _copies, _options = arguments[:5]
    filename = arguments[5] if len(arguments) > 5 else None
    try:
        payload = _read_cups_input(filename)
    except (CUPSPrintError, OSError) as exc:
        _print_to_stderr("ERROR", str(exc))
        return BACKEND_FAILED
    content_type = _raw_image_content_type(payload)
    if content_type:
        return submit_image(device_uri, payload, content_type)
    return submit_markdown(device_uri, title, payload)


def main() -> int:
    if sys.argv[1:2] == ["--filter"]:
        return run_filter(sys.argv[2:])
    if Path(sys.argv[0]).name == "pc1-pdf-to-markdown":
        return run_filter(sys.argv[1:])
    return run_backend(sys.argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
