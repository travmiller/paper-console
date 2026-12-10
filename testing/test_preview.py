"""Receipt previews: real print code, no printing, no network, nothing saved."""

import asyncio
import io
import socket

import pytest
import requests
from fastapi import HTTPException
from PIL import Image

import app.last_good as last_good
import app.main as main
import app.preview as preview
from app.config import ModuleInstance


def _preview(module_type, config=None, name=""):
    module = ModuleInstance(type=module_type, name=name, config=config or {})
    return asyncio.run(main.preview_module(module))


def test_preview_returns_the_receipt_as_a_png():
    response = _preview("quotes", name="Daily Quote")
    assert response.media_type == "image/png"
    image = Image.open(io.BytesIO(response.body))
    assert image.width == 384
    assert image.height > 100


def test_preview_saves_nothing(tmp_path):
    # Quotes remembers recent picks so they don't repeat; a preview must not use one up.
    _preview("quotes", name="Daily Quote")
    assert not last_good.LAST_GOOD_DIR.exists() or not any(last_good.LAST_GOOD_DIR.iterdir())


def test_preview_never_opens_a_network_connection():
    with preview.preview_context():
        with pytest.raises(OSError):
            socket.create_connection(("example.com", 80), timeout=1)
        with pytest.raises(requests.exceptions.ConnectionError):
            requests.get("http://example.com", timeout=1)


def test_network_guard_only_applies_inside_previews():
    with preview.preview_context():
        pass
    # getaddrinfo for localhost needs no network; it must work again outside a preview.
    assert socket.getaddrinfo("localhost", 80)


def test_online_module_previews_offline_without_waiting():
    response = _preview("weather", name="Weather")
    assert response.media_type == "image/png"


def test_interactive_modules_are_not_previewed():
    with pytest.raises(HTTPException) as caught:
        _preview("adventure", name="Adventure")
    assert caught.value.status_code == 422


def test_unknown_module_type_is_not_found():
    with pytest.raises(HTTPException) as caught:
        _preview("no-such-module")
    assert caught.value.status_code == 404
