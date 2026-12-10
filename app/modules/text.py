from typing import Any, Dict, List
from app.config import TextConfig
from app.drivers.printer_mock import PrinterDriver
from app.module_registry import register_module
from app import receipt
from app.receipt import print_top

DEFAULT_CONTENT_DOC = {"type": "doc", "content": [{"type": "paragraph"}]}


@register_module(
    type_id="text",
    label="Note",
    description="A note or checklist you write here",
    icon="note-pencil",
    offline=True,
    category="utilities",
    config_schema={
        "type": "object",
        "description": "A note or checklist you write here.",
        "properties": {
            "content_doc": {
                "type": "object",
                "title": "Note",
                "default": DEFAULT_CONTENT_DOC,
            }
        },
    },
    ui_schema={
        "content_doc": {
            "ui:widget": "richtext",
            "ui:placeholder": "Write a note, a list or a checklist…",
        }
    },
)
def format_text_receipt(printer: PrinterDriver, config: TextConfig, module_name: str = None):
    """Prints a static text note from a TipTap JSON document."""
    header_label = module_name or "NOTE"
    print_top(printer, header_label, icon="note-pencil")
    
    print_rich_doc(printer, config.content_doc)


def print_rich_doc(printer: PrinterDriver, content_doc: Any):
    """Print a TipTap JSON document body (shared by Text/Note and Slack prints)."""
    content_doc = _normalize_content_doc(content_doc)

    if _doc_has_visible_content(content_doc):
        _print_rich_doc(printer, content_doc)
    else:
        printer.print_body("No content.")


def _normalize_content_doc(content_doc: Any) -> Dict[str, Any]:
    if not isinstance(content_doc, dict):
        return {"type": "doc", "content": [{"type": "paragraph"}]}

    if content_doc.get("type") != "doc":
        return {"type": "doc", "content": [{"type": "paragraph"}]}

    content = content_doc.get("content")
    if not isinstance(content, list):
        return {"type": "doc", "content": []}

    return content_doc


def _doc_has_visible_content(node: Any) -> bool:
    if not isinstance(node, dict):
        return False

    node_type = node.get("type")
    if node_type == "horizontalRule":
        return True
    if node_type == "text":
        return bool((node.get("text") or "").strip())

    children = node.get("content") or []
    if not isinstance(children, list):
        return False
    return any(_doc_has_visible_content(child) for child in children)


BLOCK_SPACE = 8  # between blocks of different kinds, such as a paragraph and a list


def _block_group(node: Any) -> str:
    kind = node.get("type") if isinstance(node, dict) else ""
    if kind in ("bulletList", "orderedList", "taskList"):
        return "list"
    return kind or ""


def _print_rich_doc(printer: PrinterDriver, doc: Dict[str, Any]):
    previous = ""
    for node in doc.get("content", []):
        group = _block_group(node)
        if previous and group != "horizontalRule" and previous != "horizontalRule":
            if group != previous or group == "heading":
                receipt.space(printer, BLOCK_SPACE)
        _print_block_node(printer, node, indent="")
        previous = group


def _print_block_node(printer: PrinterDriver, node: Dict[str, Any], indent: str = ""):
    if not isinstance(node, dict):
        return

    node_type = node.get("type")

    if node_type == "heading":
        heading_text = _extract_plain_text(node).strip()
        if heading_text:
            if indent:
                _print_multiline(printer, f"{indent}{heading_text}", style="bold")
            else:
                level = (node.get("attrs") or {}).get("level") or 2
                receipt.print_headline(printer, heading_text, size=24 if level <= 1 else 22, space_after=2)
        return

    if node_type == "paragraph":
        paragraph_text = _extract_plain_text(node)
        style = _infer_paragraph_style(node)
        _print_multiline(printer, f"{indent}{paragraph_text}", style=style, allow_blank=True)
        return

    if node_type == "horizontalRule":
        receipt.print_divider(printer)
        return

    if node_type == "bulletList":
        _print_unordered_list(printer, node, indent)
        return

    if node_type == "orderedList":
        _print_ordered_list(printer, node, indent)
        return

    if node_type == "taskList":
        _print_task_list(printer, node, indent)
        return

    # Unknown block fallback: print extracted text if present.
    fallback_text = _extract_plain_text(node).strip()
    if fallback_text:
        _print_multiline(printer, f"{indent}{fallback_text}", style="regular")


LIST_CHILD_INDENT = "    "


def _list_level(indent: str) -> int:
    return len(indent) // len(LIST_CHILD_INDENT)


def _print_unordered_list(printer: PrinterDriver, node: Dict[str, Any], indent: str):
    for item in node.get("content", []):
        _print_list_item(printer, item, indent, marker="bullet")


def _print_ordered_list(printer: PrinterDriver, node: Dict[str, Any], indent: str):
    attrs = node.get("attrs") or {}
    start = attrs.get("start", 1)
    try:
        index = int(start)
    except Exception:
        index = 1

    for item in node.get("content", []):
        _print_list_item(printer, item, indent, marker="number", label=f"{index}.")
        index += 1


def _print_task_list(printer: PrinterDriver, node: Dict[str, Any], indent: str):
    for item in node.get("content", []):
        if not isinstance(item, dict):
            continue
        attrs = item.get("attrs") or {}
        _print_list_item(printer, item, indent, marker="checkbox", checked=bool(attrs.get("checked")))


def _print_list_item(
    printer: PrinterDriver,
    item: Dict[str, Any],
    indent: str,
    *,
    marker: str,
    label: str = "",
    checked: bool = False,
):
    """Print one list item with the printer's hanging indent and drawn markers."""
    if not isinstance(item, dict):
        return

    children = item.get("content") or []
    if not isinstance(children, list):
        children = []

    text = ""
    style = "regular"
    deferred_nodes: List[Dict[str, Any]] = []
    printed_primary = False

    for child in children:
        if not isinstance(child, dict):
            continue
        child_type = child.get("type")
        if not printed_primary and child_type in {"paragraph", "heading"}:
            text = _extract_plain_text(child).strip()
            style = "bold" if child_type == "heading" else _infer_paragraph_style(child)
            printed_primary = True
            continue
        deferred_nodes.append(child)

    printer.print_list_item(
        text,
        marker=marker,
        label=label,
        checked=checked,
        level=_list_level(indent),
        style=style,
    )

    for node in deferred_nodes:
        _print_block_node(printer, node, indent=indent + LIST_CHILD_INDENT)


def _print_multiline(
    printer: PrinterDriver,
    text: str,
    style: str = "regular",
    allow_blank: bool = False,
):
    if text == "":
        if allow_blank:
            _print_blank_line(printer)
        return

    for line in text.split("\n"):
        if line == "":
            if allow_blank:
                _print_blank_line(printer)
            continue
        printer.print_text(line, style)


def _print_blank_line(printer: PrinterDriver):
    if hasattr(printer, "feed"):
        printer.feed(1)
    else:
        printer.print_text(" ", "regular")


def _extract_plain_text(node: Any) -> str:
    if not isinstance(node, dict):
        return ""

    node_type = node.get("type")
    if node_type == "text":
        return node.get("text") or ""
    if node_type == "hardBreak":
        return "\n"

    children = node.get("content") or []
    if not isinstance(children, list):
        return ""
    return "".join(_extract_plain_text(child) for child in children)


def _infer_paragraph_style(node: Dict[str, Any]) -> str:
    """Infer a single style for a paragraph when all marked text agrees."""
    children = node.get("content") or []
    if not isinstance(children, list):
        return "regular"

    mark_sets = []
    for child in children:
        if not isinstance(child, dict) or child.get("type") != "text":
            continue
        text = child.get("text") or ""
        if not text.strip():
            continue

        marks = child.get("marks") or []
        if not isinstance(marks, list):
            marks = []
        mark_types = set()
        for mark in marks:
            if isinstance(mark, dict) and mark.get("type"):
                mark_types.add(mark["type"])
        mark_sets.append(mark_types)

    if not mark_sets:
        return "regular"
    if all(mark_set == {"bold"} for mark_set in mark_sets):
        return "bold"
    if all(mark_set == {"italic"} for mark_set in mark_sets):
        return "italic"
    if all("bold" in mark_set for mark_set in mark_sets):
        return "bold"
    if all("italic" in mark_set for mark_set in mark_sets):
        return "italic"
    return "regular"
