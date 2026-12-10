from pathlib import Path

import pytest

from app import receipt_markdown
from app.config import PrintWebhookConfig
from app.modules import print_webhook

FIXTURE = Path(__file__).parent / "fixtures" / "markdown_receipt.md"


def _kinds(blocks):
    return [block["type"] for block in blocks]


def test_split_title_takes_a_leading_level_one_heading():
    assert receipt_markdown.split_title("\n# Shop **day**\n\nBody") == ("Shop day", "\nBody")
    assert receipt_markdown.split_title("## Not a title\nBody") == (None, "## Not a title\nBody")
    assert receipt_markdown.split_title("Body\n# Later") == (None, "Body\n# Later")


def test_parse_maps_each_construct_to_a_receipt_block():
    blocks = receipt_markdown.parse(FIXTURE.read_text())

    assert _kinds(blocks) == [
        "heading", "paragraph",
        "heading", "item", "item", "item", "item", "item",
        "heading", "item", "item",
        "item", "item",
        "quote", "rule", "paragraph",
    ]
    tasks = [b for b in blocks if b.get("marker") == "checkbox"]
    assert [t["checked"] for t in tasks] == [True, False, False, False]
    nested = next(b for b in blocks if b["text"].startswith("wipe"))
    assert nested["marker"] == "bullet" and nested["level"] == 1


def test_inline_markup_is_removed_and_links_are_kept():
    (block,) = receipt_markdown.parse(
        "Read **this** and _that_ in `code_name` at [the docs](https://example.com/a) "
        "or <https://pc1.example/b>."
    )

    assert block["text"] == "Read this and that in code_name at the docs or pc1.example/b."
    assert block["links"] == [
        ("the docs", "https://example.com/a"),
        ("https://pc1.example/b", "https://pc1.example/b"),
    ]


def test_list_items_continue_and_number():
    blocks = receipt_markdown.parse("3. first\n   still first\n4) second")

    assert [(b["label"], b["text"]) for b in blocks] == [("3.", "first still first"), ("4.", "second")]


def test_tables_become_one_item_per_row():
    blocks = receipt_markdown.parse("| Part | Qty |\n|---|---|\n| Side | 2 |\n| Top | 1 |")

    assert [b["text"] for b in blocks] == ["Side: 2", "Top: 1"]


def test_code_blocks_keep_their_lines_verbatim():
    (block,) = receipt_markdown.parse("```\n**not bold**\n# not a heading\n```")

    assert block == {"type": "code", "text": "**not bold**\n# not a heading"}


class _CallPrinter:
    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        if not name.startswith("print_"):
            raise AttributeError(name)
        return lambda *args, **kwargs: self.calls.append((name, args, kwargs))


def test_print_markdown_uses_receipt_styles_and_lists_links_as_qr_codes():
    printer = _CallPrinter()

    receipt_markdown.print_markdown(
        printer, "## Plan\n- [ ] Order [paper](https://example.com/paper)\n\n> Note"
    )

    names = [name for name, _, _ in printer.calls]
    assert names == [
        "print_block",  # the heading, as a headline
        "print_space",
        "print_list_item",
        "print_space",
        "print_quote",
        "print_block",  # the LINK section
        "print_block",  # its QR code with the link's words beside it
    ]
    assert printer.calls[0][2]["text"] == "Plan"
    _, args, kwargs = printer.calls[2]
    assert args == ("Order paper",) and kwargs["marker"] == "checkbox" and kwargs["checked"] is False
    assert printer.calls[5][2]["text"] == "LINK"
    assert printer.calls[-1][2]["text"] == "paper\nexample.com/paper"


def test_print_markdown_prints_alt_text_when_an_image_cannot_load():
    printer = _CallPrinter()

    def failing_loader(url):
        raise ValueError("private host")

    receipt_markdown.print_markdown(printer, "![Floor plan](http://10.0.0.5/plan.png)", load_image=failing_loader)

    assert printer.calls == [("print_caption", ("[Image: Floor plan]",), {})]


def test_print_endpoint_accepts_text_markdown_and_uses_its_heading_as_title():
    job = print_webhook.parse_request_payload(
        content_type="text/markdown; charset=utf-8",
        body=b"# Groceries\n- [ ] eggs",
        config=PrintWebhookConfig(),
        module_name="Agent Inbox",
    )

    assert job == {"job_type": "markdown", "title": "Groceries", "text": "- [ ] eggs"}


def test_print_endpoint_json_accepts_markdown_items():
    job = print_webhook.parse_request_payload(
        content_type="application/json",
        body=b'{"title": "Plan", "items": [{"type": "markdown", "text": "- a"}]}',
        config=PrintWebhookConfig(),
        module_name="Agent Inbox",
    )

    assert job["items"] == [{"type": "markdown", "text": "- a"}]


def test_print_endpoint_refuses_markdown_when_text_is_disabled():
    with pytest.raises(ValueError, match="text is disabled"):
        print_webhook.parse_request_payload(
            content_type="text/markdown",
            body=b"hi",
            config=PrintWebhookConfig(accept_text=False),
            module_name="Agent Inbox",
        )


def test_markdown_renders_through_the_real_driver(monkeypatch):
    from render_all_prints import CapturePrinter

    printer = CapturePrinter()
    printer.reset_buffer(200)
    receipt_markdown.print_markdown(printer, FIXTURE.read_text(), links_as_qr=False)
    printer.flush_buffer()

    (bitmap,) = printer.captured_bitmaps
    assert bitmap.width == 384
    assert bitmap.height > 400
