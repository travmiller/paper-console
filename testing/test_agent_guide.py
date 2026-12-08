import asyncio

from starlette.requests import Request

import app.main as main_module
from app.agent_guide import build_agent_guide, body_columns
from app.config import ChannelConfig, ChannelModuleAssignment, ModuleInstance


def _modules():
    return {
        "inbox": ModuleInstance(
            id="inbox",
            type="print_webhook",
            name="Agent Inbox",
            config={"endpoint_path": "agent", "print_when_channel_active": False},
        ),
        "door": ModuleInstance(
            id="door",
            type="print_webhook",
            name="Front Door",
            config={"endpoint_path": "front-door", "token": "s3cret-token", "accept_images": False},
        ),
        "weather": ModuleInstance(id="weather", type="weather", name="Weather", config={}),
    }


def _guide(**overrides):
    kwargs = dict(
        base_url="http://pc-1.local/",
        modules=_modules(),
        channels={4: ChannelConfig(modules=[ChannelModuleAssignment(module_id="door", order=0)])},
        dial_position=4,
        printer=object(),
    )
    kwargs.update(overrides)
    return build_agent_guide(**kwargs)


def test_guide_lists_each_print_endpoint_with_how_it_can_be_used():
    guide = _guide()

    assert "Agent Inbox: POST http://pc-1.local/hook/agent\n    prints on any channel; no token" in guide
    assert "Front Door: POST http://pc-1.local/hook/front-door" in guide
    assert "prints only when the dial is on channel 4 (now yes)" in guide
    assert "accepts markdown and plain text, JSON" in guide
    assert "Weather" not in guide


def test_guide_never_contains_a_token():
    assert "s3cret-token" not in _guide()


def test_guide_example_uses_a_real_endpoint_and_wait():
    assert "curl -X POST 'http://pc-1.local/hook/agent?wait=true'" in _guide()


def test_guide_says_how_to_add_an_endpoint_when_there_is_none():
    guide = _guide(modules={})

    assert "None yet" in guide
    assert "/hook/<endpoint>" in guide


def test_body_columns_comes_from_the_driver_font():
    from render_all_prints import CapturePrinter

    # 384 dots of IBM Plex Mono at the body size.
    assert 30 <= body_columns(CapturePrinter()) <= 40
    assert body_columns(object()) == 35


def test_agents_txt_route_uses_the_request_host(monkeypatch):
    monkeypatch.setattr(main_module.settings, "modules", _modules())
    monkeypatch.setattr(main_module.settings, "channels", {})
    monkeypatch.setattr(main_module.dial, "read_position", lambda: 1)
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "scheme": "http",
            "path": "/agents.txt",
            "query_string": b"",
            "headers": [(b"host", b"paper.lan:8000")],
            "server": ("paper.lan", 8000),
        }
    )

    guide = asyncio.run(main_module.agent_guide(request))

    assert "POST http://paper.lan:8000/hook/agent" in guide
