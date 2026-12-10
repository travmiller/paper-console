"""Nested JSON replies print as code: Plex Mono, straight quotes, indents kept."""

import json

from app.modules import webhook


class _TextPrinter:
    """A printer that can't draw: drawn blocks arrive as their text."""

    def __init__(self):
        self.text = []
        self.captions = []

    def print_text(self, text):
        self.text.append(text)

    def print_body(self, text):
        self.text.append(text)

    def print_caption(self, text):
        self.captions.append(text)


def test_nested_json_prints_as_code_with_straight_quotes():
    printer = _TextPrinter()
    data = [[{"name": "it's", "tags": ["a", "b"]}]]
    webhook._print_reply(printer, data)
    assert printer.text == [json.dumps(data, indent=2, ensure_ascii=False)]
    assert '"name": "it\'s"' in printer.text[0]


def test_long_json_stops_and_counts_what_it_left_out():
    printer = _TextPrinter()
    data = [[i] for i in range(30)]  # 92 lines once indented
    webhook._print_reply(printer, data)
    lines = json.dumps(data, indent=2).split("\n")
    assert printer.text[0].count("\n") == webhook.MAX_CODE_LINES - 1
    assert printer.captions == [f"+{len(lines) - webhook.MAX_CODE_LINES} more lines"]
